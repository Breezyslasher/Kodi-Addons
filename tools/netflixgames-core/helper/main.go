// SPDX-License-Identifier: MIT

// nfhelper connects to a Netflix cloud game for the game player of Kodi.
//
// stdin, a JSON on each line: first the data of the game, then the commands
//
//	{"cmd": "key", "name": "up"} {"cmd": "qr", "rows": ["0110"]} {"cmd": "type", "text": "abc"} {"cmd": "stop"}
//
// stdout, a JSON on each line: {"event": "window" | "playing" | "phone" | "phones" | "idle" | "menu" | "code" | "type" |
// "reconnecting" | "reconnected" | "log" | "ended"}
// The Kodi game core connects to the unix socket named in the data: it gets the video, the sound and the QR code
// and sends what the player presses. The end of stdin (Kodi was closed) stops the game too.
package main

import (
	"bufio"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"slices"
	"strconv"
	"sync"
	"sync/atomic"
	"time"

	"github.com/gorilla/websocket"
	"github.com/pion/interceptor"
	"github.com/pion/rtcp"
	"github.com/pion/rtp/codecs"
	"github.com/pion/webrtc/v4"
	"github.com/pion/webrtc/v4/pkg/media/samplebuilder"
)

// Messages on the socket: a byte (kind), the size (4 bytes, big endian), the content
const (
	toCoreVideo = 1
	toCoreAudio = 2
	toCoreQR    = 3
	toCoreEnd   = 4
	toCoreMouse = 5 // 1 byte: the game takes a mouse

	fromCorePad      = 1 // port, 2 bytes of buttons (libretro order), 4 axes of 2 bytes
	fromCoreKey      = 2 // 2 bytes Linux code, 1 byte down
	fromCorePointer  = 3 // 2 bytes x, 2 bytes y (pixels of the video)
	fromCoreKeyframe = 4
)

const (
	idleWarning = 480 * time.Second // As the website: a warning, then the end
	idleEnd     = 120 * time.Second
	keyMenu     = 68 // F10, kept for the menu of Kodi
	keyCode     = 67 // F9, kept for the code of the phones
	keyType     = 66 // F8, kept for the keyboard on the screen

	reconnectLimit = 150 * time.Second // As the website
	answerLimit    = 3 * time.Second
	pongLimit      = 10 * time.Second
)

type server struct {
	URL    string `json:"url"`
	Token  string `json:"token"`
	Join   string `json:"join"`
	Beacon string `json:"beacon"`
}

type gameData struct {
	ClientID string   `json:"clientId"`
	Servers  []server `json:"servers"`
	Socket   string   `json:"socket"`
	Seconds  int      `json:"seconds"`
	Features struct {
		MaxControllers int `json:"maxControllers"`
	} `json:"features"`
	// What to send to the game. Both: it is not known what the game takes besides the phones
	Keys bool `json:"keys"` // A keyboard and a mouse
	Pad  bool `json:"pad"`  // A gamepad, without it the buttons are sent as keys
}

var outLock sync.Mutex

// event writes a line for Kodi, the fields are name, value, name, value...
func event(name string, fields ...any) {
	line := map[string]any{"event": name}
	for i := 0; i+1 < len(fields); i += 2 {
		line[fields[i].(string)] = fields[i+1]
	}
	data, _ := json.Marshal(line)
	outLock.Lock()
	defer outLock.Unlock()
	os.Stdout.Write(append(data, '\n'))
}

func logf(format string, args ...any) { event("log", "text", fmt.Sprintf(format, args...)) }

type game struct {
	data    gameData
	peer    *webrtc.PeerConnection
	socket  *websocket.Conn
	sending sync.Mutex
	url     string
	session struct { // What the game server wants to see again after a lost connection
		ID     json.RawMessage `json:"gameStartTokenId"`
		Secret json.RawMessage `json:"reconnectSecret"`
	}
	pong    atomic.Int64 // Time of the last answer to a ping
	core    net.Conn
	coreLk  sync.Mutex
	input   *webrtc.DataChannel
	keys    *device
	mouse   *device
	pad     *device
	video   *webrtc.TrackRemote
	qr      []byte
	phones  int
	idle    *time.Timer
	frames  int
	once    sync.Once
	reason  string
	detail  string
	done    chan struct{}
	stopped chan struct{}
}

func (g *game) stop(reason, detail string) {
	g.once.Do(func() {
		g.reason, g.detail = reason, detail
		close(g.done)
	})
}

func (g *game) say(kind string, body any) {
	g.sending.Lock()
	defer g.sending.Unlock()
	if g.socket != nil {
		g.socket.SetWriteDeadline(time.Now().Add(3 * time.Second))
		g.socket.WriteJSON(map[string]any{kind: body})
	}
}

func (g *game) toCore(kind byte, content []byte) {
	g.coreLk.Lock()
	defer g.coreLk.Unlock()
	if kind == toCoreQR {
		g.qr = content
	}
	if g.core == nil {
		return
	}
	head := make([]byte, 5, 5+len(content))
	head[0] = kind
	binary.BigEndian.PutUint32(head[1:], uint32(len(content)))
	g.core.SetWriteDeadline(time.Now().Add(2 * time.Second))
	if _, err := g.core.Write(append(head, content...)); err != nil {
		g.core.Close()
		g.core = nil
	}
}

func (g *game) askKeyframe() {
	if track := g.video; track != nil {
		g.peer.WriteRTCP([]rtcp.Packet{&rtcp.PictureLossIndication{MediaSSRC: uint32(track.SSRC())}})
	}
}

func newPeer() (*webrtc.PeerConnection, error) {
	media := &webrtc.MediaEngine{}
	feedback := []webrtc.RTCPFeedback{{Type: "nack"}, {Type: "nack", Parameter: "pli"}, {Type: "ccm", Parameter: "fir"}}
	for payload, profile := range map[webrtc.PayloadType]string{102: "42e01f", 104: "4d001f", 106: "64001f"} {
		err := media.RegisterCodec(webrtc.RTPCodecParameters{PayloadType: payload, RTPCodecCapability: webrtc.RTPCodecCapability{
			MimeType: webrtc.MimeTypeH264, ClockRate: 90000, RTCPFeedback: feedback,
			SDPFmtpLine: "level-asymmetry-allowed=1;packetization-mode=1;profile-level-id=" + profile}}, webrtc.RTPCodecTypeVideo)
		if err != nil {
			return nil, err
		}
	}
	if err := media.RegisterCodec(webrtc.RTPCodecParameters{PayloadType: 111, RTPCodecCapability: webrtc.RTPCodecCapability{
		MimeType: webrtc.MimeTypeOpus, ClockRate: 48000, Channels: 2,
		SDPFmtpLine: "minptime=10;useinbandfec=1;stereo=1"}}, webrtc.RTPCodecTypeAudio); err != nil {
		return nil, err
	}
	registry := &interceptor.Registry{}
	if err := webrtc.ConfigureNack(media, registry); err != nil {
		return nil, err
	}
	if err := webrtc.ConfigureRTCPReports(registry); err != nil {
		return nil, err
	}
	// The video comes back by itself when the network does: wait as long as for the control connection
	settings := webrtc.SettingEngine{}
	settings.SetICETimeouts(5*time.Second, reconnectLimit, 2*time.Second)
	api := webrtc.NewAPI(webrtc.WithMediaEngine(media), webrtc.WithInterceptorRegistry(registry), webrtc.WithSettingEngine(settings))
	return api.NewPeerConnection(webrtc.Configuration{BundlePolicy: webrtc.BundlePolicyMaxBundle})
}

// Connection

func (g *game) connect() error {
	peer, err := newPeer()
	if err != nil {
		return err
	}
	g.peer = peer
	for _, kind := range []webrtc.RTPCodecType{webrtc.RTPCodecTypeAudio, webrtc.RTPCodecTypeVideo} {
		if _, err = peer.AddTransceiverFromKind(kind, webrtc.RTPTransceiverInit{Direction: webrtc.RTPTransceiverDirectionRecvonly}); err != nil {
			return err
		}
	}
	unordered, noRetransmits := false, uint16(0)
	for _, label := range []string{"input", "feedback", "stats"} {
		channel, err := peer.CreateDataChannel(label, &webrtc.DataChannelInit{Ordered: &unordered, MaxRetransmits: &noRetransmits})
		if err != nil {
			return err
		}
		if label == "input" {
			g.input = channel
			channel.OnOpen(g.startInput)
			channel.OnMessage(g.onInputMessage)
		}
	}
	peer.OnTrack(g.onTrack)
	peer.OnConnectionStateChange(func(state webrtc.PeerConnectionState) {
		logf("webrtc %s", state)
		if state == webrtc.PeerConnectionStateFailed {
			g.stop("connection", "webrtc failed")
		}
	})
	offer, err := peer.CreateOffer(nil)
	if err != nil {
		return err
	}
	gathered := webrtc.GatheringCompletePromise(peer)
	if err = peer.SetLocalDescription(offer); err != nil {
		return err
	}
	select {
	case <-gathered:
	case <-time.After(5 * time.Second):
	}
	var last error
	for _, target := range g.data.Servers {
		dialer := websocket.Dialer{HandshakeTimeout: 8 * time.Second, Proxy: http.ProxyFromEnvironment}
		socket, _, err := dialer.Dial(target.URL, http.Header{"Origin": {"https://www.netflix.com"}})
		if err != nil {
			logf("game server refused %v", err)
			last = err
			continue
		}
		g.socket, g.url = socket, target.URL
		g.say("start", map[string]any{"gameStartToken": target.Token, "sdp": peer.LocalDescription().SDP, "friendlyName": "Kodi",
			"clientId": g.data.ClientID, "clientType": "WEB", "startRequestNum": 0, "beaconToken": target.Beacon,
			"clientVersion": "", "deviceModel": "", "gameJoinToken": target.Join, "deviceTypeId": ""})
		go g.listen()
		go g.ping()
		return nil
	}
	return fmt.Errorf("no game server answered: %w", last)
}

func (g *game) ping() {
	for sequence := 1; ; sequence++ {
		select {
		case <-g.done:
			return
		case <-time.After(30 * time.Second):
			sent := time.Now().UnixNano()
			g.say("ping", map[string]int{"sequence": sequence})
			time.AfterFunc(pongLimit, func() {
				if g.pong.Load() < sent {
					g.dropSocket() // Nobody answers: the reader sees the end and connects again
				}
			})
		}
	}
}

// listen reads the messages of the game server until the end of the game
func (g *game) listen() {
	defer close(g.stopped)
	for {
		ended, err := g.readMessages()
		if ended {
			return
		}
		select {
		case <-g.done:
			return
		default:
		}
		if g.session.Secret == nil {
			g.stop("connection", err.Error())
			return
		}
		logf("connection lost: %s", secrets.ReplaceAllString(err.Error(), "..."))
		if !g.reconnect() {
			g.stop("connection", "the game server could not be reached again")
			return
		}
	}
}

// readMessages returns true when the game server ended the session, else the error of the connection
func (g *game) readMessages() (bool, error) {
	for {
		_, data, err := g.socket.ReadMessage()
		if err != nil {
			return false, err
		}
		if g.handle(data) {
			return true, nil
		}
	}
}

func (g *game) handle(data []byte) bool {
	var message map[string]json.RawMessage
	if json.Unmarshal(data, &message) != nil {
		return false
	}
	for kind, body := range message {
		if g.onMessage(kind, body) {
			return true
		}
	}
	return false
}

func (g *game) dropSocket() {
	g.sending.Lock()
	defer g.sending.Unlock()
	if g.socket != nil {
		g.socket.Close()
	}
}

// reconnect opens the control connection again, the video has its own connection
func (g *game) reconnect() bool {
	event("reconnecting")
	g.dropSocket()
	limit := time.Now().Add(reconnectLimit)
	for attempt := 0; time.Now().Before(limit); attempt++ {
		if attempt > 0 {
			select {
			case <-g.done:
				return false
			case <-time.After(min(500*time.Millisecond<<min(attempt, 5), 8*time.Second)):
			}
		}
		dialer := websocket.Dialer{HandshakeTimeout: 5 * time.Second, Proxy: http.ProxyFromEnvironment}
		socket, _, err := dialer.Dial(g.url, http.Header{"Origin": {"https://www.netflix.com"}})
		if err != nil {
			continue
		}
		g.sending.Lock()
		g.socket = socket
		g.sending.Unlock()
		g.say("reconnect", map[string]any{"gameStartTokenId": g.session.ID, "reconnectSecret": g.session.Secret,
			"reconnectRequestNum": attempt})
		socket.SetReadDeadline(time.Now().Add(answerLimit))
		_, data, err := socket.ReadMessage()
		if err != nil {
			socket.Close()
			continue
		}
		socket.SetReadDeadline(time.Time{})
		if g.handle(data) {
			return false // The game has ended meanwhile
		}
		g.say("clientState", map[string]any{"interactive": true, "visibility": "VISIBLE"})
		g.askKeyframe()
		event("reconnected")
		return true
	}
	return false
}

// onMessage returns true when the game server ended the session
func (g *game) onMessage(kind string, body json.RawMessage) bool {
	var content struct {
		SDP    string `json:"sdp"`
		Info   string `json:"info"`
		ID     string `json:"id"`
		Client []struct {
			ClientType string `json:"clientType"`
			State      struct {
				Plugged *bool `json:"plugged"`
			} `json:"state"`
		} `json:"client"`
	}
	json.Unmarshal(body, &content)
	switch kind {
	case "mediaResponse":
		if err := g.peer.SetRemoteDescription(webrtc.SessionDescription{Type: webrtc.SDPTypeAnswer, SDP: content.SDP}); err != nil {
			g.stop("player", "answer refused: "+err.Error())
			return false
		}
		g.say("clientState", map[string]any{"interactive": true, "visibility": "VISIBLE"})
		g.say("clientLimit", map[string]int{"max": max(1, g.data.Features.MaxControllers)})
	case "failed", "stopped", "disconnected":
		logf("%s %.300s", kind, body)
		if kind == "failed" {
			g.stop("connection", kind)
		} else {
			g.stop("game_ended", kind)
		}
		return true
	case "info":
		g.onIdle(content.Info)
	case "clientList":
		phones := 0
		for _, client := range content.Client {
			if client.ClientType == "MOBILE" && (client.State.Plugged == nil || *client.State.Plugged) {
				phones++
			}
		}
		if phones != g.phones {
			event("phones", "count", phones)
			if phones > g.phones {
				g.toCore(toCoreQR, nil)
			}
			g.phones = phones
		}
	case "clientConnectionRequest":
		if g.phones == 0 && g.data.Pad { // Not when the keyboard can play it
			event("phone")
		}
	case "clientUiActionRequest":
		logf("request of the game %s", content.ID)
		if content.ID == "stop_game" {
			g.stop("game_ended", "stop_game")
		}
	case "pong":
		g.pong.Store(time.Now().UnixNano())
	case "connected":
		json.Unmarshal(body, &g.session)
	case "redirect":
		// The same server on another port: closing the socket makes the reader connect again
		var target struct {
			Redirect int `json:"port"`
		}
		if address, err := url.Parse(g.url); err == nil && json.Unmarshal(body, &target) == nil && target.Redirect > 0 {
			address.Host = net.JoinHostPort(address.Hostname(), strconv.Itoa(target.Redirect))
			g.url = address.String()
			go g.dropSocket()
		}
	default:
		logf("message %s", kind) // The name only: a message can hold secrets
	}
	return false
}

func (g *game) onIdle(info string) {
	if g.idle != nil {
		g.idle.Stop()
	}
	if info == "INPUT_IDLE" {
		g.idle = time.AfterFunc(idleWarning, func() {
			event("idle")
			g.idle = time.AfterFunc(idleEnd, func() { g.stop("idle", "") })
		})
	}
}

// Video and sound

func (g *game) onTrack(track *webrtc.TrackRemote, _ *webrtc.RTPReceiver) {
	logf("stream %s %s", track.Codec().MimeType, track.Codec().SDPFmtpLine)
	if track.Kind() == webrtc.RTPCodecTypeAudio {
		for {
			packet, _, err := track.ReadRTP()
			if err != nil {
				return
			}
			if len(packet.Payload) > 0 {
				g.toCore(toCoreAudio, packet.Payload)
			}
		}
	}
	g.video = track
	g.askKeyframe()
	builder := samplebuilder.New(120, &codecs.H264Packet{}, track.Codec().ClockRate)
	for {
		packet, _, err := track.ReadRTP()
		if err != nil {
			return
		}
		builder.Push(packet)
		for sample := builder.Pop(); sample != nil; sample = builder.Pop() {
			if sample.PrevDroppedPackets > 0 && g.frames > 0 {
				g.askKeyframe()
			}
			g.toCore(toCoreVideo, sample.Data)
			if g.frames++; g.frames == 1 {
				event("playing")
			}
		}
	}
}

// Input

func (g *game) startInput() {
	send := func(data []byte) { g.input.Send(data) }
	if g.data.Keys {
		g.keys = newDevice("Standard Keyboard", keyboardKeys, nil, send)
		g.mouse = newDevice("Mouse", []uint16{272, 273, 274}, []*axis{{code: 0, maximum: 1280}, {code: 1, maximum: 720}}, send)
		g.mouse.wheel = true
		g.keys.connect()
		g.mouse.connect()
	}
	if g.data.Pad {
		var axes []*axis
		for _, code := range []byte{0, 1, 3, 4} {
			axes = append(axes, &axis{code: code, initial: 500, value: 500, maximum: 1000})
		}
		g.pad = newDevice("Gamepad", padKeys, axes, send)
		g.pad.connect()
	}
	time.AfterFunc(1500*time.Millisecond, func() {
		for _, item := range g.devices() {
			item.Lock()
			logf("input %s accepted %v", item.name, item.connected)
			item.Unlock()
		}
	})
}

func (g *game) devices() []*device {
	return slices.DeleteFunc([]*device{g.keys, g.mouse, g.pad}, func(d *device) bool { return d == nil })
}

func (g *game) onInputMessage(message webrtc.DataChannelMessage) {
	for _, item := range g.devices() {
		if item.receive(message.Data) {
			return
		}
	}
}

func (g *game) tap(name string) {
	if turn, ok := map[string]int32{"wheelup": -120, "wheeldown": 120}[name]; ok {
		if g.mouse != nil {
			g.mouse.turn(turn) // Up is negative, as in a browser
		}
		return
	}
	if code, ok := remoteKeys[name]; ok && g.keys != nil {
		g.keys.key(code, true)
		time.AfterFunc(75*time.Millisecond, func() { g.keys.key(code, false) })
	}
	if code, ok := remotePad[name]; ok && g.pad != nil {
		g.pad.key(code, true)
		time.AfterFunc(75*time.Millisecond, func() { g.pad.key(code, false) })
	}
}

// write types a text and Enter, the characters that a US keyboard does not have are left out
func (g *game) write(text string) {
	if g.keys == nil {
		return
	}
	const shift = 42
	press := func(code uint16, shifted bool) {
		if shifted {
			g.keys.key(shift, true)
			time.Sleep(20 * time.Millisecond)
		}
		g.keys.key(code, true)
		time.Sleep(40 * time.Millisecond)
		g.keys.key(code, false)
		if shifted {
			g.keys.key(shift, false)
		}
		time.Sleep(40 * time.Millisecond)
	}
	for _, char := range text {
		if code, ok := plainKeys[char]; ok {
			press(code, false)
		} else if code, ok := shiftedKeys[char]; ok {
			press(code, true)
		}
	}
	press(28, false)
}

func (g *game) onPad(content []byte) {
	if len(content) < 11 {
		return
	}
	buttons := binary.BigEndian.Uint16(content[1:])
	stick := func(i int) int { return int(int16(binary.BigEndian.Uint16(content[3+i*2:]))) }
	if g.pad != nil {
		for i, code := range padOrder {
			g.pad.key(code, buttons>>i&1 == 1)
		}
		values := map[byte]uint32{}
		for i, code := range []byte{0, 1, 3, 4} {
			values[code] = uint32((stick(i) + 32768) * 1000 / 65535)
			if value := stick(i); value > -4000 && value < 4000 {
				values[code] = 500
			}
		}
		g.pad.move(values)
	} else if g.keys != nil {
		for code, mask := range padAsKeys {
			down := buttons&mask != 0
			switch code {
			case 103:
				down = down || stick(1) < -16000
			case 108:
				down = down || stick(1) > 16000
			case 105:
				down = down || stick(0) < -16000
			case 106:
				down = down || stick(0) > 16000
			}
			g.keys.key(code, down)
		}
	}
}

// Kodi

func (g *game) commands(reader *bufio.Reader) {
	for {
		line, err := reader.ReadBytes('\n')
		if err != nil {
			g.stop("stopped", "Kodi closed the connection")
			return
		}
		var command struct {
			Cmd  string   `json:"cmd"`
			Name string   `json:"name"`
			Rows []string `json:"rows"`
			Text string   `json:"text"`
		}
		if json.Unmarshal(line, &command) != nil {
			continue
		}
		switch command.Cmd {
		case "key":
			g.tap(command.Name)
		case "type":
			go g.write(command.Text)
		case "qr":
			var content []byte
			for _, row := range command.Rows {
				content = append(content, row...)
			}
			g.toCore(toCoreQR, content)
		case "stop":
			g.stop("stopped", "Kodi")
		}
	}
}

func (g *game) serveCore(listener net.Listener) {
	conn, err := listener.Accept()
	listener.Close()
	if err != nil {
		return
	}
	g.coreLk.Lock()
	g.core = conn
	g.coreLk.Unlock()
	if g.data.Keys && !g.data.Pad {
		g.toCore(toCoreMouse, []byte{1})
	}
	if g.qr != nil {
		g.toCore(toCoreQR, g.qr)
	}
	g.askKeyframe()
	reader := bufio.NewReader(conn)
	head := make([]byte, 5)
	for {
		if _, err := io.ReadFull(reader, head); err != nil {
			g.stop("stopped", "the player of Kodi was closed")
			return
		}
		size := binary.BigEndian.Uint32(head[1:])
		if size > 1024 {
			g.stop("player", "wrong message of the game core")
			return
		}
		content := make([]byte, size)
		if _, err := io.ReadFull(reader, content); err != nil {
			continue
		}
		switch {
		case head[0] == fromCorePad:
			g.onPad(content)
		case head[0] == fromCoreKey && size == 3:
			code := binary.BigEndian.Uint16(content)
			if name := map[uint16]string{keyMenu: "menu", keyCode: "code", keyType: "type"}[code]; name != "" {
				if content[2] == 1 {
					event(name)
				}
			} else if code >= 272 && code <= 274 {
				if g.mouse != nil {
					g.mouse.key(code, content[2] == 1)
				}
			} else if g.keys != nil {
				g.keys.key(code, content[2] == 1)
			}
		case head[0] == fromCorePointer && size == 4:
			if g.mouse != nil {
				g.mouse.move(map[byte]uint32{0: uint32(binary.BigEndian.Uint16(content)), 1: uint32(binary.BigEndian.Uint16(content[2:]))})
			}
		case head[0] == fromCoreKeyframe:
			g.askKeyframe()
		}
	}
}

func main() {
	if len(os.Args) > 1 && os.Args[1] == "--check" {
		event("ready")
		return
	}
	reader := bufio.NewReader(os.Stdin)
	line, err := reader.ReadBytes('\n')
	g := &game{done: make(chan struct{}), stopped: make(chan struct{})}
	if err != nil || json.Unmarshal(line, &g.data) != nil {
		os.Exit(2)
	}
	listener, err := net.Listen("unix", g.data.Socket)
	if err != nil {
		event("ended", "reason", "player", "detail", err.Error())
		os.Exit(1)
	}
	defer os.Remove(g.data.Socket)
	go g.serveCore(listener)
	event("window")
	go g.commands(reader)
	if err := g.connect(); err != nil {
		g.stop("connection", secrets.ReplaceAllString(err.Error(), "..."))
	}
	time.AfterFunc(40*time.Second, func() {
		if g.frames == 0 {
			g.stop("connection", "no picture after 40 seconds")
		}
	})
	if g.data.Seconds > 0 {
		time.AfterFunc(time.Duration(g.data.Seconds)*time.Second, func() { g.stop("stopped", "time limit") })
	}
	<-g.done
	for _, item := range g.devices() {
		item.releaseAll()
	}
	if g.socket != nil {
		// The game server confirms the stop, otherwise go on without it
		g.say("stop", map[string]any{})
		select {
		case <-g.stopped:
		case <-time.After(3 * time.Second):
		}
		g.socket.Close()
	}
	g.toCore(toCoreEnd, nil)
	if g.peer != nil {
		g.peer.Close()
	}
	event("ended", "reason", g.reason, "detail", g.detail, "frames", g.frames)
}

var secrets = regexp.MustCompile(`\?[^ "]*`)
