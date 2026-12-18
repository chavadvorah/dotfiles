package main

import "testing"

func TestGreet(t *testing.T) {
	tests := []struct{ name, want string }{
		{"Ada", "Hello, Ada!"},
		{"", "Hello, !"},
	}
	for _, tt := range tests {
		if got := greet(tt.name); got != tt.want {
			t.Errorf("greet(%q) = %q, want %q", tt.name, got, tt.want)
		}
	}
}
