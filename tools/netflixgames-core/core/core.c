/* SPDX-License-Identifier: LGPL-2.1-or-later
 *
 * Game core (libretro) that shows a Netflix cloud game in the game player of Kodi.
 * The "game file" holds the path of the unix socket of nfhelper, which does the network part:
 * this side decodes the video (H.264) and the sound (Opus) and sends what the player presses.
 * The messages are described in helper/main.go. */
#include <dlfcn.h>
#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include <libavcodec/avcodec.h>
#include <libavutil/opt.h>
#include <libswresample/swresample.h>
#include <libswscale/swscale.h>

#include "libretro.h"

#define WIDTH 1920
#define HEIGHT 1080
#define RATE 48000
#define FPS 60
#define RING (RATE / 2)      /* Frames of sound that fit */
#define SOUND_MAX (RATE / 8) /* More than this waiting is late sound: skip to SOUND_KEEP */
#define SOUND_KEEP (RATE / 25)

enum { VIDEO = 1, AUDIO = 2, QR = 3, END = 4, MOUSE = 5 };
enum { PAD = 1, KEY = 2, POINTER = 3, KEYFRAME = 4 };
#define POINTER_SECONDS 4 /* The pointer hides when the mouse rests */

/* The decoders built without AV1 still name this function, only an H.265/AV1 message would reach it */
void ff_aom_uninit_film_grain_params(void *unused);
void ff_aom_uninit_film_grain_params(void *unused) { (void)unused; }

static retro_environment_t environment;
static retro_video_refresh_t show;
static retro_audio_sample_batch_t play;
static retro_input_poll_t poll_input;
static retro_input_state_t input_state;
static retro_log_printf_t kodi_log;

static int sock = -1;
static pthread_t reader;
static bool reading;
static atomic_bool ended, closing;
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static uint32_t *front, *back, *overlay;
static bool fresh, any_frame, can_dupe;
static int16_t ring[RING * 2];
static size_t ring_start, ring_count;
static uint8_t qr[177 * 177];
static int qr_size;
static atomic_bool uses_mouse; /* The game takes a mouse, otherwise no pointer is drawn */
static int video_width = 1280, video_height = 720;
static int pointer_x = WIDTH / 2, pointer_y = HEIGHT / 2, pointer_left; /* pointer_left: frames until it hides */

static void say(enum retro_log_level level, const char *format, ...)
{
    char text[400];
    va_list args;
    va_start(args, format);
    vsnprintf(text, sizeof text, format, args);
    va_end(args);
    if (kodi_log)
        kodi_log(level, "[netflixgames] %s\n", text);
}

/* Socket */

static bool read_all(void *target, size_t size)
{
    uint8_t *at = target;
    while (size) {
        ssize_t got = recv(sock, at, size, 0);
        if (got < 0 && errno == EINTR)
            continue;
        if (got <= 0)
            return false;
        at += got;
        size -= (size_t)got;
    }
    return true;
}

static void tell(uint8_t kind, const uint8_t *content, uint8_t size)
{
    uint8_t message[32] = {kind, 0, 0, 0, size};
    if (sock < 0 || size > sizeof message - 5)
        return;
    memcpy(message + 5, content, size);
    /* Never wait: a lost button state is sent again with the next change */
    send(sock, message, 5u + size, MSG_NOSIGNAL | MSG_DONTWAIT);
}

/* Decoding, all of it in the thread of the socket */

struct decoders {
    AVCodecContext *video, *audio;
    AVFrame *frame;
    AVPacket *packet;
    struct SwsContext *scale;
    SwrContext *resample;
};

static bool open_decoders(struct decoders *d)
{
    const AVCodec *h264 = avcodec_find_decoder(AV_CODEC_ID_H264), *opus = avcodec_find_decoder(AV_CODEC_ID_OPUS);
    long cores = sysconf(_SC_NPROCESSORS_ONLN);
    if (!h264 || !opus)
        return false;
    d->video = avcodec_alloc_context3(h264);
    d->audio = avcodec_alloc_context3(opus);
    d->frame = av_frame_alloc();
    d->packet = av_packet_alloc();
    if (!d->video || !d->audio || !d->frame || !d->packet)
        return false;
    d->video->flags |= AV_CODEC_FLAG_LOW_DELAY;
    d->video->thread_type = FF_THREAD_SLICE; /* Threads for whole frames would add lag */
    d->video->thread_count = cores > 4 ? 4 : cores < 1 ? 1 : (int)cores;
    d->audio->sample_rate = RATE;
    av_channel_layout_default(&d->audio->ch_layout, 2);
    return avcodec_open2(d->video, h264, NULL) == 0 && avcodec_open2(d->audio, opus, NULL) == 0;
}

static void close_decoders(struct decoders *d)
{
    avcodec_free_context(&d->video);
    avcodec_free_context(&d->audio);
    av_frame_free(&d->frame);
    av_packet_free(&d->packet);
    sws_freeContext(d->scale);
    swr_free(&d->resample);
}

static void on_picture(struct decoders *d)
{
    AVFrame *f = d->frame;
    d->scale = sws_getCachedContext(d->scale, f->width, f->height, f->format, WIDTH, HEIGHT, AV_PIX_FMT_BGR0,
                                    f->width == WIDTH && f->height == HEIGHT ? SWS_POINT : SWS_BILINEAR, NULL, NULL, NULL);
    if (!d->scale)
        return;
    int matrix = f->colorspace == AVCOL_SPC_BT470BG || f->colorspace == AVCOL_SPC_SMPTE170M ? SWS_CS_ITU601 : SWS_CS_ITU709;
    sws_setColorspaceDetails(d->scale, sws_getCoefficients(matrix), f->color_range == AVCOL_RANGE_JPEG,
                             sws_getCoefficients(SWS_CS_DEFAULT), 1, 0, 1 << 16, 1 << 16);
    uint8_t *planes[4] = {(uint8_t *)back};
    int strides[4] = {WIDTH * 4};
    sws_scale(d->scale, (const uint8_t *const *)f->data, f->linesize, 0, f->height, planes, strides);
    pthread_mutex_lock(&lock);
    video_width = f->width;
    video_height = f->height;
    uint32_t *swap = front;
    front = back;
    back = swap;
    fresh = true;
    if (!any_frame)
        say(RETRO_LOG_INFO, "first picture %dx%d", f->width, f->height);
    any_frame = true;
    pthread_mutex_unlock(&lock);
}

static void on_sound(struct decoders *d)
{
    static int16_t samples[RATE / 4 * 2];
    AVFrame *f = d->frame;
    if (!d->resample) {
        AVChannelLayout stereo;
        av_channel_layout_default(&stereo, 2);
        if (swr_alloc_set_opts2(&d->resample, &stereo, AV_SAMPLE_FMT_S16, RATE, &f->ch_layout, f->format, f->sample_rate, 0,
                                NULL) < 0 || swr_init(d->resample) < 0)
            return;
    }
    uint8_t *target[1] = {(uint8_t *)samples};
    int count = swr_convert(d->resample, target, RATE / 4, (const uint8_t **)f->extended_data, f->nb_samples);
    if (count <= 0)
        return;
    pthread_mutex_lock(&lock);
    if (ring_count + (size_t)count > SOUND_MAX) {
        size_t skip = ring_count > SOUND_KEEP ? ring_count - SOUND_KEEP : 0;
        ring_start = (ring_start + skip) % RING;
        ring_count -= skip;
    }
    for (int i = 0; i < count && ring_count < RING; i++, ring_count++)
        memcpy(ring + (ring_start + ring_count) % RING * 2, samples + i * 2, 4);
    pthread_mutex_unlock(&lock);
}

static void decode(struct decoders *d, AVCodecContext *codec, uint8_t *data, int size)
{
    d->packet->data = data;
    d->packet->size = size;
    int result = avcodec_send_packet(codec, d->packet);
    while (result >= 0 && (result = avcodec_receive_frame(codec, d->frame)) >= 0) {
        if (codec == d->video)
            on_picture(d);
        else
            on_sound(d);
        av_frame_unref(d->frame);
    }
    if (result < 0 && result != AVERROR(EAGAIN) && codec == d->video)
        tell(KEYFRAME, NULL, 0);
}

static void on_qr(const uint8_t *data, uint32_t size)
{
    int side = 0;
    while ((uint32_t)(side * side) < size)
        side++;
    pthread_mutex_lock(&lock);
    qr_size = (uint32_t)(side * side) == size && size <= sizeof qr ? side : 0;
    if (qr_size)
        memcpy(qr, data, size);
    fresh = true;
    pthread_mutex_unlock(&lock);
}

static void *read_messages(void *unused)
{
    struct decoders d = {0};
    uint8_t head[5], *data = NULL;
    uint32_t room = 0;
    (void)unused;
    if (!open_decoders(&d))
        say(RETRO_LOG_ERROR, "the decoders cannot be opened");
    else
        while (read_all(head, sizeof head)) {
            uint32_t size = (uint32_t)head[1] << 24 | (uint32_t)head[2] << 16 | (uint32_t)head[3] << 8 | head[4];
            if (size > 16u << 20)
                break;
            if (size + AV_INPUT_BUFFER_PADDING_SIZE > room) {
                uint8_t *more = realloc(data, room = size * 2 + 65536);
                if (!more)
                    break;
                data = more;
            }
            if (!read_all(data, size) || head[0] == END)
                break;
            memset(data + size, 0, AV_INPUT_BUFFER_PADDING_SIZE);
            if (head[0] == VIDEO)
                decode(&d, d.video, data, (int)size);
            else if (head[0] == AUDIO)
                decode(&d, d.audio, data, (int)size);
            else if (head[0] == QR)
                on_qr(data, size);
            else if (head[0] == MOUSE)
                uses_mouse = size && data[0];
        }
    free(data);
    close_decoders(&d);
    ended = true;
    return NULL;
}

/* Input */

static const struct { unsigned retro; uint16_t code; } KEYS[] = {
    {RETROK_ESCAPE, 1}, {RETROK_1, 2}, {RETROK_2, 3}, {RETROK_3, 4}, {RETROK_4, 5}, {RETROK_5, 6}, {RETROK_6, 7},
    {RETROK_7, 8}, {RETROK_8, 9}, {RETROK_9, 10}, {RETROK_0, 11}, {RETROK_MINUS, 12}, {RETROK_EQUALS, 13},
    {RETROK_BACKSPACE, 14}, {RETROK_TAB, 15}, {RETROK_q, 16}, {RETROK_w, 17}, {RETROK_e, 18}, {RETROK_r, 19},
    {RETROK_t, 20}, {RETROK_y, 21}, {RETROK_u, 22}, {RETROK_i, 23}, {RETROK_o, 24}, {RETROK_p, 25},
    {RETROK_LEFTBRACKET, 26}, {RETROK_RIGHTBRACKET, 27}, {RETROK_RETURN, 28}, {RETROK_LCTRL, 29}, {RETROK_a, 30},
    {RETROK_s, 31}, {RETROK_d, 32}, {RETROK_f, 33}, {RETROK_g, 34}, {RETROK_h, 35}, {RETROK_j, 36}, {RETROK_k, 37},
    {RETROK_l, 38}, {RETROK_SEMICOLON, 39}, {RETROK_QUOTE, 40}, {RETROK_BACKQUOTE, 41}, {RETROK_LSHIFT, 42},
    {RETROK_BACKSLASH, 43}, {RETROK_z, 44}, {RETROK_x, 45}, {RETROK_c, 46}, {RETROK_v, 47}, {RETROK_b, 48},
    {RETROK_n, 49}, {RETROK_m, 50}, {RETROK_COMMA, 51}, {RETROK_PERIOD, 52}, {RETROK_SLASH, 53}, {RETROK_RSHIFT, 54},
    {RETROK_LALT, 56}, {RETROK_SPACE, 57}, {RETROK_KP_ENTER, 96}, {RETROK_RCTRL, 97}, {RETROK_RALT, 100},
    {RETROK_HOME, 102}, {RETROK_UP, 103}, {RETROK_PAGEUP, 104}, {RETROK_LEFT, 105}, {RETROK_RIGHT, 106},
    {RETROK_END, 107}, {RETROK_DOWN, 108}, {RETROK_PAGEDOWN, 109}, {RETROK_INSERT, 110}, {RETROK_DELETE, 111}, {RETROK_F8, 66}, {RETROK_F9, 67}, {RETROK_F10, 68},
};
#define KEY_COUNT (sizeof KEYS / sizeof *KEYS)

static void send_input(void)
{
    static uint8_t keys[KEY_COUNT], last[11];
    uint8_t pad[11] = {0};
    unsigned buttons = 0;
    for (unsigned i = 0; i < 16; i++)
        if (input_state(0, RETRO_DEVICE_JOYPAD, 0, i))
            buttons |= 1u << i;
    pad[1] = (uint8_t)(buttons >> 8);
    pad[2] = (uint8_t)buttons;
    for (unsigned i = 0; i < 4; i++) {
        int value = input_state(0, RETRO_DEVICE_ANALOG, i / 2, i % 2);
        pad[3 + i * 2] = (uint8_t)((unsigned)value >> 8);
        pad[4 + i * 2] = (uint8_t)value;
    }
    if (memcmp(pad, last, sizeof pad)) {
        memcpy(last, pad, sizeof pad);
        tell(PAD, pad, sizeof pad);
    }
    for (unsigned i = 0; i < KEY_COUNT; i++) {
        uint8_t down = input_state(0, RETRO_DEVICE_KEYBOARD, 0, KEYS[i].retro) != 0;
        if (down != keys[i]) {
            keys[i] = down;
            tell(KEY, (uint8_t[]){(uint8_t)(KEYS[i].code >> 8), (uint8_t)KEYS[i].code, down}, 3);
        }
    }
}

/* Position of the mouse on an X11 desktop
 *
 * Kodi tells only the movements, a pointer made of them drifts away from the one of the desktop. The library is
 * loaded only when it is there. Without X11 (LibreELEC) there is no other pointer: the movements are enough. */

typedef struct { unsigned sequence; } xcb_cookie;
struct focus_reply { uint8_t type, revert; uint16_t sequence; uint32_t length, window; };
struct pointer_reply { uint8_t type, same_screen; uint16_t sequence; uint32_t length, root, child; int16_t root_x, root_y, x, y; };
struct geometry_reply { uint8_t type, depth; uint16_t sequence; uint32_t length, root; int16_t x, y; uint16_t width, height; };
struct property_reply { uint8_t type, format; uint16_t sequence; uint32_t length, kind, after, count; uint8_t pad[12]; };

static struct {
    void *library, *connection;
    uint32_t window; /* The window of Kodi, once it was seen with the focus */
    void (*disconnect)(void *);
    int (*has_error)(void *);
    xcb_cookie (*focus)(void *);
    struct focus_reply *(*focus_reply)(void *, xcb_cookie, void **);
    xcb_cookie (*pointer)(void *, uint32_t);
    struct pointer_reply *(*pointer_reply)(void *, xcb_cookie, void **);
    xcb_cookie (*geometry)(void *, uint32_t);
    struct geometry_reply *(*geometry_reply)(void *, xcb_cookie, void **);
    xcb_cookie (*property)(void *, uint8_t, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t);
    struct property_reply *(*property_reply)(void *, xcb_cookie, void **);
} x11;

static void close_x11(void)
{
    if (x11.connection)
        x11.disconnect(x11.connection);
    if (x11.library)
        dlclose(x11.library);
    memset(&x11, 0, sizeof x11);
}

static void open_x11(void)
{
    void *(*open_display)(const char *, int *);
    if (!getenv("DISPLAY") || getenv("WAYLAND_DISPLAY") || !(x11.library = dlopen("libxcb.so.1", RTLD_NOW | RTLD_LOCAL)))
        return;
#define LOAD(target, name) (*(void **)&(target) = dlsym(x11.library, name))
    if (LOAD(open_display, "xcb_connect") && LOAD(x11.disconnect, "xcb_disconnect") &&
        LOAD(x11.has_error, "xcb_connection_has_error") && LOAD(x11.focus, "xcb_get_input_focus") &&
        LOAD(x11.focus_reply, "xcb_get_input_focus_reply") && LOAD(x11.pointer, "xcb_query_pointer") &&
        LOAD(x11.pointer_reply, "xcb_query_pointer_reply") && LOAD(x11.geometry, "xcb_get_geometry") &&
        LOAD(x11.geometry_reply, "xcb_get_geometry_reply") && LOAD(x11.property, "xcb_get_property") &&
        LOAD(x11.property_reply, "xcb_get_property_reply"))
        x11.connection = open_display(NULL, NULL);
#undef LOAD
    if (!x11.connection || x11.has_error(x11.connection))
        close_x11();
}

/* The window with the focus when it is the one of Kodi, 0 otherwise */
static uint32_t find_window(void)
{
    enum { WM_CLASS = 67, STRING = 31 };
    void *error = NULL;
    uint32_t window = 0;
    struct focus_reply *focus = x11.focus_reply(x11.connection, x11.focus(x11.connection), &error);
    free(error);
    if (focus && focus->window > 1) {
        error = NULL;
        struct property_reply *name = x11.property_reply(
            x11.connection, x11.property(x11.connection, 0, focus->window, WM_CLASS, STRING, 0, 16), &error);
        free(error);
        if (name && name->format == 8 && name->count >= 4 && !strncasecmp((const char *)(name + 1), "kodi", 4))
            window = focus->window;
        free(name);
    }
    free(focus);
    return window;
}

/* Put the pointer where the one of the desktop is, returns false when that is not known */
static bool place_pointer(void)
{
    bool placed = false;
    void *error = NULL;
    if (!x11.connection || x11.has_error(x11.connection) || (!x11.window && !(x11.window = find_window())))
        return false;
    xcb_cookie asked = x11.pointer(x11.connection, x11.window), size_asked = x11.geometry(x11.connection, x11.window);
    struct pointer_reply *at = x11.pointer_reply(x11.connection, asked, &error);
    free(error);
    error = NULL;
    struct geometry_reply *size = x11.geometry_reply(x11.connection, size_asked, &error);
    free(error);
    if (at && size && at->same_screen && size->width && size->height) {
        /* Kodi shows the picture as big as it fits, in the middle */
        double scale = (double)size->width / WIDTH, other = (double)size->height / HEIGHT;
        scale = other < scale ? other : scale;
        double x = (at->x - (size->width - WIDTH * scale) / 2) / scale, y = (at->y - (size->height - HEIGHT * scale) / 2) / scale;
        pointer_x = x < 0 ? 0 : x > WIDTH - 1 ? WIDTH - 1 : (int)(x + 0.5);
        pointer_y = y < 0 ? 0 : y > HEIGHT - 1 ? HEIGHT - 1 : (int)(y + 0.5);
        placed = true;
    } else
        x11.window = 0;
    free(at);
    free(size);
    return placed;
}

static int clamp(int value, int most) { return value < 0 ? 0 : value > most ? most : value; }

/* Returns whether the pointer has to be drawn again */
static bool send_mouse(void)
{
    static const struct { unsigned retro; uint16_t code; } BUTTONS[] = {
        {RETRO_DEVICE_ID_MOUSE_LEFT, 272}, {RETRO_DEVICE_ID_MOUSE_RIGHT, 273}, {RETRO_DEVICE_ID_MOUSE_MIDDLE, 274}};
    static uint8_t down[3];
    int x = input_state(0, RETRO_DEVICE_MOUSE, 0, RETRO_DEVICE_ID_MOUSE_X);
    int y = input_state(0, RETRO_DEVICE_MOUSE, 0, RETRO_DEVICE_ID_MOUSE_Y);
    bool changed = x || y;
    if (!uses_mouse)
        return false;
    if (changed) {
        if (!place_pointer()) {
            pointer_x = clamp(pointer_x + x, WIDTH - 1);
            pointer_y = clamp(pointer_y + y, HEIGHT - 1);
        }
        unsigned px = (unsigned)(pointer_x * video_width / WIDTH), py = (unsigned)(pointer_y * video_height / HEIGHT);
        tell(POINTER, (uint8_t[]){(uint8_t)(px >> 8), (uint8_t)px, (uint8_t)(py >> 8), (uint8_t)py}, 4);
    }
    for (int i = 0; i < 3; i++) {
        uint8_t now = input_state(0, RETRO_DEVICE_MOUSE, 0, BUTTONS[i].retro) != 0;
        if (now != down[i]) {
            down[i] = now;
            changed = true;
            tell(KEY, (uint8_t[]){(uint8_t)(BUTTONS[i].code >> 8), (uint8_t)BUTTONS[i].code, now}, 3);
        }
    }
    if (changed)
        pointer_left = POINTER_SECONDS * FPS;
    else if (pointer_left && --pointer_left == 0)
        return true; /* It has just gone */
    return changed;
}

/* Picture */

static void draw_box(uint32_t *image, int x, int y, int width, int height, uint32_t color)
{
    for (int row = y; row < y + height; row++)
        for (int column = x; column < x + width; column++)
            image[row * WIDTH + column] = color;
}

static void draw_qr(uint32_t *image)
{
    /* In a corner, the game stays visible */
    int cell = 380 / (qr_size + 8), side = cell * (qr_size + 8);
    int left = WIDTH - side - 48, top = HEIGHT - side - 48;
    draw_box(image, left, top, side, side, 0xFFFFFF);
    for (int y = 0; y < qr_size; y++)
        for (int x = 0; x < qr_size; x++)
            if (qr[y * qr_size + x] == '1')
                draw_box(image, left + (x + 4) * cell, top + (y + 4) * cell, cell, cell, 0);
}

static void draw_pointer(uint32_t *image)
{
    /* An arrow: white inside, black border */
    for (int row = 0; row < 40; row++)
        for (int column = 0; column <= row * 7 / 10; column++) {
            int x = pointer_x + column, y = pointer_y + row;
            if (x >= WIDTH || y >= HEIGHT || (row > 28 && column > (40 - row) * 7 / 4))
                continue;
            bool edge = column < 2 || column > row * 7 / 10 - 2 || (row > 28 && column > (40 - row) * 7 / 4 - 3);
            image[y * WIDTH + x] = edge ? 0 : 0xFFFFFF;
        }
}

static void draw_waiting(uint32_t *image, unsigned tick)
{
    for (unsigned i = 0; i < 3; i++)
        draw_box(image, WIDTH / 2 - 70 + (int)i * 60, HEIGHT / 2 - 10, 20, 20, tick / 20 % 3 == i ? 0xE50914 : 0x303030);
}

/* libretro */

void retro_set_environment(retro_environment_t callback)
{
    struct retro_log_callback log;
    environment = callback;
    if (callback(RETRO_ENVIRONMENT_GET_LOG_INTERFACE, &log))
        kodi_log = log.log;
}
void retro_set_video_refresh(retro_video_refresh_t callback) { show = callback; }
void retro_set_audio_sample(retro_audio_sample_t callback) { (void)callback; }
void retro_set_audio_sample_batch(retro_audio_sample_batch_t callback) { play = callback; }
void retro_set_input_poll(retro_input_poll_t callback) { poll_input = callback; }
void retro_set_input_state(retro_input_state_t callback) { input_state = callback; }
void retro_init(void) {}
void retro_deinit(void) {}
unsigned retro_api_version(void) { return RETRO_API_VERSION; }
void retro_set_controller_port_device(unsigned port, unsigned device) { (void)port; (void)device; }
void retro_reset(void) {}

void retro_get_system_info(struct retro_system_info *info)
{
    memset(info, 0, sizeof *info);
    info->library_name = "Netflix Games";
    info->library_version = "1";
    info->valid_extensions = "nfgame";
    info->need_fullpath = true;
}

void retro_get_system_av_info(struct retro_system_av_info *info)
{
    memset(info, 0, sizeof *info);
    info->geometry.base_width = info->geometry.max_width = WIDTH;
    info->geometry.base_height = info->geometry.max_height = HEIGHT;
    info->geometry.aspect_ratio = 16.0f / 9.0f;
    info->timing.fps = FPS;
    info->timing.sample_rate = RATE;
}

bool retro_load_game(const struct retro_game_info *info)
{
    enum retro_pixel_format format = RETRO_PIXEL_FORMAT_XRGB8888;
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    FILE *file = info && info->path ? fopen(info->path, "r") : NULL;
    if (!file)
        return false;
    bool named = fgets(address.sun_path, sizeof address.sun_path, file) != NULL;
    fclose(file);
    address.sun_path[strcspn(address.sun_path, "\r\n")] = 0;
    if (!named || !environment(RETRO_ENVIRONMENT_SET_PIXEL_FORMAT, &format))
        return false;
    if (!environment(RETRO_ENVIRONMENT_GET_CAN_DUPE, &can_dupe))
        can_dupe = false;
    sock = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (sock < 0 || connect(sock, (struct sockaddr *)&address, sizeof address)) {
        say(RETRO_LOG_ERROR, "the helper does not answer: %s", strerror(errno));
        if (sock >= 0)
            close(sock);
        sock = -1;
        return false;
    }
    front = calloc(WIDTH * HEIGHT, 4);
    back = calloc(WIDTH * HEIGHT, 4);
    overlay = calloc(WIDTH * HEIGHT, 4);
    ended = closing = false;
    any_frame = fresh = false;
    ring_count = ring_start = 0;
    qr_size = 0;
    uses_mouse = false;
    pointer_left = 0;
    open_x11();
    reading = front && back && overlay && pthread_create(&reader, NULL, read_messages, NULL) == 0;
    return reading;
}

void retro_unload_game(void)
{
    if (sock >= 0)
        shutdown(sock, SHUT_RDWR);
    if (reading)
        pthread_join(reader, NULL);
    reading = false;
    close_x11();
    if (sock >= 0)
        close(sock);
    sock = -1;
    free(front);
    free(back);
    free(overlay);
    front = back = overlay = NULL;
}

void retro_run(void)
{
    static unsigned tick;
    static int16_t samples[RATE / FPS * 2 * 2];
    size_t count, most = RATE / FPS + RATE / FPS / 20; /* A bit more than one run: late sound is made up for */
    bool shown = true, moved;
    tick++;
    poll_input();
    send_input();
    pthread_mutex_lock(&lock);
    moved = send_mouse();
    fresh |= moved;
    if (!any_frame || ((qr_size || pointer_left) && fresh)) {
        memcpy(overlay, front, WIDTH * HEIGHT * 4);
        if (!any_frame)
            draw_waiting(overlay, tick);
        if (qr_size)
            draw_qr(overlay);
        if (pointer_left)
            draw_pointer(overlay);
        show(overlay, WIDTH, HEIGHT, WIDTH * 4);
    } else if (fresh || !can_dupe)
        show(qr_size || pointer_left ? overlay : front, WIDTH, HEIGHT, WIDTH * 4);
    else
        shown = false;
    fresh = false;
    for (count = 0; count < most && ring_count; count++, ring_count--) {
        memcpy(samples + count * 2, ring + ring_start * 2, 4);
        ring_start = (ring_start + 1) % RING;
    }
    pthread_mutex_unlock(&lock);
    if (!shown)
        show(NULL, WIDTH, HEIGHT, WIDTH * 4);
    if (count)
        play(samples, count);
    if (ended && !closing) {
        closing = true;
        environment(RETRO_ENVIRONMENT_SHUTDOWN, NULL);
    }
}

bool retro_load_game_special(unsigned type, const struct retro_game_info *info, size_t count)
{
    (void)type; (void)info; (void)count;
    return false;
}
size_t retro_serialize_size(void) { return 0; }
bool retro_serialize(void *data, size_t size) { (void)data; (void)size; return false; }
bool retro_unserialize(const void *data, size_t size) { (void)data; (void)size; return false; }
void retro_cheat_reset(void) {}
void retro_cheat_set(unsigned index, bool enabled, const char *code) { (void)index; (void)enabled; (void)code; }
unsigned retro_get_region(void) { return RETRO_REGION_NTSC; }
void *retro_get_memory_data(unsigned id) { (void)id; return NULL; }
size_t retro_get_memory_size(unsigned id) { (void)id; return 0; }
