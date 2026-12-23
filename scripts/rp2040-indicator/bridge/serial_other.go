//go:build !linux

package main

import (
	"fmt"
	"io"
)

func openSerial(path string) (io.WriteCloser, error) {
	return nil, fmt.Errorf("serial device %s is only supported on linux", path)
}
