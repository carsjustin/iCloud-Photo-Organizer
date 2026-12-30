//go:build windows

// LumaSort uses Edge WebView2 and private pipes. It never opens a network port.
package main

import (
	"bufio"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"syscall"
	"unsafe"

	webview "github.com/jchv/go-webview2"
	"golang.org/x/sys/windows"
)

var user = windows.NewLazySystemDLL("user32.dll")

func alert(message string) {
	p, _ := windows.UTF16PtrFromString(message)
	title, _ := windows.UTF16PtrFromString("LumaSort")
	user.NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(p)), uintptr(unsafe.Pointer(title)), 0x30)
}

func main() {
	runtime.LockOSThread()
	test := len(os.Args) == 2 && os.Args[1] == "--startup-test"
	if err := run(test); err != nil {
		if test {
			log.Fatal(err)
		}
		alert(err.Error())
	}
}

func run(test bool) error {
	name, _ := windows.UTF16PtrFromString("Local\\LumaSort.Desktop")
	mutex, err := windows.CreateMutex(nil, false, name)
	if err != nil {
		return errors.New("光序已在執行中。 LumaSort is already open.")
	}
	defer windows.CloseHandle(mutex)
	exe, err := os.Executable()
	if err != nil {
		return err
	}
	root := filepath.Join(filepath.Dir(exe), "app")
	html, err := os.ReadFile(filepath.Join(root, "index.html"))
	if err != nil {
		return err
	}
	cache, err := os.UserCacheDir()
	if err != nil {
		return err
	}
	if test {
		cache, err = os.MkdirTemp("", "LumaSort-test-")
		if err != nil {
			return err
		}
		defer os.RemoveAll(cache)
		log.Println("Starting WebView2 in isolated profile")
	}
	if err = os.MkdirAll(filepath.Join(cache, "LumaSort", "WebView2"), 0700); err != nil {
		return err
	}
	key := make([]byte, 24)
	if _, err = rand.Read(key); err != nil {
		return err
	}
	token := hex.EncodeToString(key)
	screen := user.NewProc("GetSystemMetrics")
	sw, _, _ := screen.Call(0)
	sh, _, _ := screen.Call(1)
	dpi, _, _ := user.NewProc("GetDpiForSystem").Call()
	scale := func(n int) uint { return uint(n) * uint(dpi) / 96 }
	width, height := min(scale(1100), uint(sw)*96/100), min(scale(750), uint(sh)*91/100)
	w := webview.NewWithOptions(webview.WebViewOptions{
		DataPath: filepath.Join(cache, "LumaSort", "WebView2"), AutoFocus: true,
		WindowOptions: webview.WindowOptions{Title: "LumaSort", Width: width, Height: height, Center: true, IconId: 2},
	})
	if w == nil {
		return errors.New("無法開啟 WebView2。 Please install Microsoft Edge WebView2 Runtime.")
	}
	defer w.Destroy()
	w.SetSize(int(min(width, scale(720))), int(min(height, scale(540))), webview.HintMin)
	cmd := exec.Command(filepath.Join(root, "python.exe"), "-B", "-X", "utf8", "-u", "desktop.py")
	cmd.Dir = root
	cmd.Env = append(os.Environ(), fmt.Sprintf("LUMASORT_HWND=%d", uintptr(w.Window())))
	if test {
		log.Println("Starting embedded worker")
		cmd.Stderr = os.Stderr
		cmd.Env = append(cmd.Env, "LOCALAPPDATA="+cache)
	}
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: windows.CREATE_NO_WINDOW}
	in, err := cmd.StdinPipe()
	if err != nil {
		return err
	}
	out, err := cmd.StdoutPipe()
	if err != nil {
		return err
	}
	if err = cmd.Start(); err != nil {
		return err
	}
	defer cmd.Wait()
	defer in.Close()
	done := make(chan struct{})
	defer close(done)
	// Only the local, in-memory document knows the key. No paths come from URLs.
	err = w.Bind("nativeSend", func(secret, payload string) error {
		if secret != token || !json.Valid([]byte(payload)) || strings.ContainsAny(payload, "\r\n") {
			return errors.New("Invalid request")
		}
		_, err := fmt.Fprintln(in, payload)
		return err
	})
	if err != nil {
		return err
	}
	go func() {
		lines := bufio.NewScanner(out)
		lines.Buffer(make([]byte, 65536), 32<<20)
		for lines.Scan() {
			if !json.Valid(lines.Bytes()) {
				continue
			}
			line := lines.Text()
			w.Dispatch(func() { w.Eval("window.receive?.(" + line + ");") })
		}
		select {
		case <-done:
			return
		default:
			w.Dispatch(func() {
				if test {
					log.Println("Worker stopped")
					w.Terminate()
					return
				}
				alert("無法連線到本機處理程序，請重新解壓縮程式。\nThe local worker stopped. Extract the entire ZIP and try again.")
				w.Terminate()
			})
		}
	}()
	document := strings.Replace(string(html), "__SESSION_KEY__", token, 1)
	if test {
		return startupTest(w, cache, document)
	}
	w.SetHtml(document)
	w.Run()
	return nil
}
