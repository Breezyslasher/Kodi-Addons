// SPDX-License-Identifier: MIT

package main

import (
	"encoding/binary"
	"math/rand"
	"sync"
	"time"
)

// Input protocol of the Netflix cloud games over the "input" data channel (port of player/nfinput.py)

const (
	flagAck = 1
	flagIni = 2
	flagFin = 4
)

var stepTable = []int{0, 1, 2, 3, 4, 6, 8, 12, 16, 20, 24, 32, 40, 48, 50, 64}

type axis struct {
	code    byte
	initial uint32
	maximum uint32
	value   uint32
}

type snapshot struct {
	seq  uint32
	time uint32
	data []byte
	sent int
	free int
}

// device is one input device (a keyboard, a mouse, a gamepad)
type device struct {
	sync.Mutex
	name      string
	keys      []uint16
	axes      []*axis
	wheel     bool // Only the mouse has one (relative axis 8)
	turned    int32
	hasTurned bool
	send      func([]byte)
	start     time.Time
	session   uint32
	seq       uint32
	stateSeq  uint32
	id        uint32
	connected bool
	closed    bool
	waiting   map[uint32]bool
	pressed   map[uint16]bool
	history   []*snapshot
	edgeFree  int
	timer     int
}

func newDevice(name string, keys []uint16, axes []*axis, send func([]byte)) *device {
	seq := rand.Uint32()
	return &device{name: name, keys: keys, axes: axes, send: send, start: time.Now(), session: 1 + uint32(rand.Intn(1048575)),
		seq: seq, stateSeq: seq, waiting: map[uint32]bool{}, pressed: map[uint16]bool{}}
}

func (d *device) now() uint32 { return uint32(time.Since(d.start).Milliseconds()) }

func be24(value uint32) []byte { return []byte{byte(value >> 16), byte(value >> 8), byte(value)} }

func (d *device) control(flags, seq, ack uint32, body []byte, reliable bool) {
	if reliable {
		d.waiting[seq] = true
	}
	d.controlOut(flags, seq, ack, body, reliable, 50)
}

func (d *device) controlOut(flags, seq, ack uint32, body []byte, reliable bool, delay int) {
	if d.closed || (reliable && !d.waiting[seq]) {
		return
	}
	out := make([]byte, 20, 20+len(body))
	for i, value := range []uint32{flags<<20 | d.id, d.session, seq, ack, d.now()} {
		binary.BigEndian.PutUint32(out[i*4:], value)
	}
	d.send(append(out, body...))
	if reliable {
		time.AfterFunc(time.Duration(delay)*time.Millisecond, func() {
			d.Lock()
			defer d.Unlock()
			d.controlOut(flags, seq, ack, body, true, min(delay*2, 3200))
		})
	}
}

func (d *device) connect() {
	d.Lock()
	defer d.Unlock()
	body := []byte{0, 0, 0, byte(len(d.name)), 0, 0, 0, 0, 0, 0, 0, 0}
	body = append(body, d.name...)
	for _, a := range d.axes {
		body = append(body, 0x30|a.code>>4)
		body = append(body, be24(uint32(a.code&15)<<20|a.initial)...)
		body = append(body, be24(a.maximum)...)
	}
	for _, key := range d.keys {
		body = binary.BigEndian.AppendUint16(body, 0x1000|key)
	}
	if d.wheel {
		body = append(body, 0x28)
	}
	d.control(flagIni, d.seq, 0, body, true)
}

// receive tells whether the message was for this device
func (d *device) receive(data []byte) bool {
	if len(data) < 20 || data[0]&0x80 != 0 {
		return false // Rumble is not supported
	}
	d.Lock()
	defer d.Unlock()
	word := func(i int) uint32 { return binary.BigEndian.Uint32(data[i*4:]) }
	flags, id, session, seq, ack, stamp := word(0)>>20&15, word(0)&0xFFFFF, word(1), word(2), word(3), word(4)
	if session != d.session && !(d.connected && id == d.id) {
		return false
	}
	if flags&flagIni != 0 && !d.connected {
		d.id, d.connected = id, true
	}
	if flags&flagAck != 0 {
		delete(d.waiting, ack)
	}
	if flags&flagFin != 0 {
		d.control(flagAck|flagFin, 0, seq, nil, false)
		d.closed = true
		return true
	}
	var pongs []byte
	body := data[20:]
	for pos := 0; pos < len(body); {
		size := 0
		left := len(body) - pos
		switch kind := body[pos] >> 4; {
		case kind == 11 && left >= 8:
			if body[pos+3]&1 == 0 {
				pongs = binary.BigEndian.AppendUint32(pongs, 0xB0000001)
				pongs = binary.BigEndian.AppendUint32(pongs, stamp)
			}
			size = 8
		case kind == 13 && left >= 4:
			size = 4 + int(binary.BigEndian.Uint16(body[pos+2:]))
			event("log", "text", "input error of the game server")
		case kind == 5 && left >= 4:
			size = 4 + int(body[pos+1]) + int(binary.BigEndian.Uint16(body[pos+2:]))
		case kind == 1:
			size = 2
		case kind == 3:
			size = 7
		case kind == 2 || kind == 4 || kind == 10:
			size = 1
		}
		if size == 0 {
			break
		}
		pos += size
	}
	if pongs != nil {
		d.seq++
		d.control(flagAck, d.seq, seq, pongs, true)
	} else if len(body) > 0 || flags&flagAck == 0 {
		d.control(flagAck, 0, seq, nil, false)
	}
	return true
}

func (d *device) push(edge bool) {
	if !d.connected || d.closed {
		return
	}
	var data []byte
	for _, a := range d.axes {
		if a.value != a.initial {
			data = append(data, 0x30|a.code>>4)
			data = append(data, be24(uint32(a.code&15)<<20|a.value)...)
		}
	}
	for _, key := range d.keys {
		if d.pressed[key] {
			data = binary.BigEndian.AppendUint16(data, 0x1000|key)
		}
	}
	if d.hasTurned {
		data = append(append(data, 0x28), be24(uint32(d.turned)&0xFFFFFF)...)
		d.hasTurned = false
	}
	d.stateSeq++
	d.history = append([]*snapshot{{seq: d.stateSeq, time: d.now(), data: data, free: d.edgeFree}}, d.history...)
	if len(d.history) > 10 {
		d.history = d.history[:10]
	}
	if edge {
		d.edgeFree = 0
	} else {
		d.edgeFree = min(d.edgeFree+1, 64)
	}
	d.timer++
	d.flush(d.timer)
}

func (d *device) flush(timer int) {
	if timer != d.timer || d.closed || len(d.history) == 0 {
		return
	}
	now := d.now()
	var groups []*snapshot
	for _, item := range d.history {
		if item.sent >= 5 || now-item.time > 65535 {
			break
		}
		groups = append(groups, item)
	}
	repeat := 500
	if len(groups) > 0 {
		repeat = 50 << groups[0].sent
	} else if now-d.history[0].time < 65535 {
		groups = d.history[:1]
	} else {
		return
	}
	index := 0
	for i, step := range stepTable {
		if step <= groups[0].free {
			index = i
		}
	}
	out := binary.BigEndian.AppendUint32(nil, 0x80<<24|uint32(index)<<20|d.id)
	out = binary.BigEndian.AppendUint32(out, groups[0].seq)
	out = binary.BigEndian.AppendUint32(out, now)
	for _, item := range groups {
		if len(out)+4+len(item.data) > 500 {
			break
		}
		out = binary.BigEndian.AppendUint16(out, uint16(len(item.data)))
		out = binary.BigEndian.AppendUint16(out, uint16(now-item.time))
		out = append(out, item.data...)
		item.sent++
	}
	d.send(out)
	time.AfterFunc(time.Duration(repeat)*time.Millisecond, func() {
		d.Lock()
		defer d.Unlock()
		d.flush(timer)
	})
}

func (d *device) key(code uint16, down bool) {
	d.Lock()
	defer d.Unlock()
	if d.pressed[code] == down {
		return
	}
	if down {
		d.pressed[code] = true
	} else {
		delete(d.pressed, code)
	}
	d.push(true)
}

func (d *device) move(values map[byte]uint32) {
	d.Lock()
	defer d.Unlock()
	changed := false
	for _, a := range d.axes {
		if value, ok := values[a.code]; ok && value != a.value {
			a.value, changed = value, true
		}
	}
	if changed {
		d.push(false)
	}
}

// turn moves the wheel, 120 is one step
func (d *device) turn(delta int32) {
	d.Lock()
	defer d.Unlock()
	d.turned += delta
	d.hasTurned = true
	d.push(false)
}

func (d *device) releaseAll() {
	d.Lock()
	defer d.Unlock()
	if len(d.pressed) > 0 {
		d.pressed = map[uint16]bool{}
		d.push(true)
	}
}
