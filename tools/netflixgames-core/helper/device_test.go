package main

import (
	"bufio"
	"encoding/hex"
	"fmt"
	"os"
	"sync"
	"testing"
	"time"
)

// Speaks with the input server of the website (tools/check_input.js), run by it with NFPEER=1
func TestPeer(t *testing.T) {
	if os.Getenv("NFPEER") == "" {
		t.Skip("run by check_input.js")
	}
	out := os.NewFile(3, "out")
	var lock sync.Mutex
	send := func(data []byte) { lock.Lock(); fmt.Fprintln(out, hex.EncodeToString(data)); lock.Unlock() }
	g := &game{keys: newDevice("Standard Keyboard", keyboardKeys, nil, send),
		mouse: newDevice("Mouse", []uint16{272, 273, 274}, []*axis{{code: 0, maximum: 1280}, {code: 1, maximum: 720}}, send)}
	var axes []*axis
	for _, code := range []byte{0, 1, 3, 4} {
		axes = append(axes, &axis{code: code, initial: 500, value: 500, maximum: 1000})
	}
	g.pad = newDevice("Gamepad", padKeys, axes, send)
	go func() {
		scanner := bufio.NewScanner(os.Stdin)
		for scanner.Scan() {
			data, _ := hex.DecodeString(scanner.Text())
			for _, item := range g.devices() {
				if item.receive(data) {
					break
				}
			}
		}
	}()
	g.mouse.wheel = true
	for _, item := range g.devices() {
		item.connect()
	}
	step := func() { time.Sleep(80 * time.Millisecond) }
	time.Sleep(500 * time.Millisecond)
	g.keys.key(28, true)
	step()
	g.keys.key(28, false)
	step()
	g.tap("up")
	step()
	step()
	g.mouse.move(map[byte]uint32{0: 640, 1: 360})
	step()
	g.mouse.key(272, true)
	step()
	g.mouse.key(272, false)
	step()
	g.mouse.turn(-120)
	step()
	g.write("aB?")
	step()
	g.onPad([]byte{0, 0, 1, 0x7F, 0xFF, 0x80, 0, 0, 0, 0, 0})
	step()
	g.onPad([]byte{0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0})
	step()
	time.Sleep(300 * time.Millisecond)
	fmt.Fprintln(os.Stderr, "unacked", len(g.keys.waiting), len(g.mouse.waiting), len(g.pad.waiting))
}
