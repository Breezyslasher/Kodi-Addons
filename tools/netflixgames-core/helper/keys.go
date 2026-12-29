// SPDX-License-Identifier: MIT

package main

// The keys the website announces to the game (Linux input codes)
var keyboardKeys = []uint16{1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72, 73, 74, 75, 76, 77, 78, 79, 80, 81, 82, 83, 87, 88, 90, 91, 92, 93, 94, 96, 97, 98, 100, 102, 103, 104, 105, 106, 107, 108, 109, 110, 111, 113, 114, 115, 116, 117, 119, 121, 122, 123, 124, 128, 131, 133, 135, 137, 138, 140, 142, 143, 155, 157, 158, 159, 161, 163, 164, 165, 172, 173, 183, 184, 185, 186, 187, 188, 189, 190, 191, 192, 193, 194, 217, 353, 364, 438}

// The buttons of a gamepad, in the order of the website: A B X Y L1 R1 L2 R2 Select Start L3 R3 Up Down Left Right Home
var padKeys = []uint16{304, 305, 307, 308, 310, 311, 312, 313, 314, 315, 317, 318, 544, 545, 546, 547, 316}

// The buttons of libretro (B Y Select Start Up Down Left Right A X L R L2 R2 L3 R3, by the place on a SNES pad)
// as buttons of the website (by the place on an Xbox pad)
var padOrder = []uint16{304, 307, 314, 315, 544, 545, 546, 547, 305, 308, 310, 311, 312, 313, 317, 318}

// The same buttons as keys, for the games that take a keyboard: the bottom button is Enter, the right one is Escape
var padAsKeys = map[uint16]uint16{
	28: 1 << 0, 57: 1 << 1, 15: 1 << 2, 25: 1 << 3, 103: 1 << 4, 108: 1 << 5, 105: 1 << 6, 106: 1 << 7,
	1: 1 << 8, 18: 1 << 9, 16: 1 << 10, 19: 1 << 11, 42: 1 << 12, 29: 1 << 13,
}

// The remote of Kodi
var remoteKeys = map[string]uint16{
	"up": 103, "down": 108, "left": 105, "right": 106, "select": 28, "escape": 1, "space": 57,
	"1": 2, "2": 3, "3": 4, "4": 5, "5": 6, "6": 7, "7": 8, "8": 9, "9": 10, "0": 11,
}
var remotePad = map[string]uint16{
	"up": 544, "down": 545, "left": 546, "right": 547, "select": 304, "escape": 305, "space": 315,
}

// The characters of a US keyboard
var plainKeys = map[rune]uint16{' ': 57, '1': 2, '2': 3, '3': 4, '4': 5, '5': 6, '6': 7, '7': 8, '8': 9, '9': 10, '0': 11, '-': 12, '=': 13, 'q': 16, 'w': 17, 'e': 18, 'r': 19, 't': 20, 'y': 21, 'u': 22, 'i': 23, 'o': 24, 'p': 25, '[': 26, ']': 27, 'a': 30, 's': 31, 'd': 32, 'f': 33, 'g': 34, 'h': 35, 'j': 36, 'k': 37, 'l': 38, ';': 39, '\'': 40, '`': 41, '\\': 43, 'z': 44, 'x': 45, 'c': 46, 'v': 47, 'b': 48, 'n': 49, 'm': 50, ',': 51, '.': 52, '/': 53}
var shiftedKeys = map[rune]uint16{'!': 2, '@': 3, '#': 4, '$': 5, '%': 6, '^': 7, '&': 8, '*': 9, '(': 10, ')': 11, '_': 12, '+': 13, 'Q': 16, 'W': 17, 'E': 18, 'R': 19, 'T': 20, 'Y': 21, 'U': 22, 'I': 23, 'O': 24, 'P': 25, '{': 26, '}': 27, 'A': 30, 'S': 31, 'D': 32, 'F': 33, 'G': 34, 'H': 35, 'J': 36, 'K': 37, 'L': 38, ':': 39, '"': 40, '~': 41, '|': 43, 'Z': 44, 'X': 45, 'C': 46, 'V': 47, 'B': 48, 'N': 49, 'M': 50, '<': 51, '>': 52, '?': 53}
