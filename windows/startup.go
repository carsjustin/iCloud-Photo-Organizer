//go:build windows

package main

import (
	_ "embed"
	"encoding/json"
	"errors"
	"image"
	"image/jpeg"
	"log"
	"os"
	"path/filepath"
	"strings"
	"time"

	webview "github.com/jchv/go-webview2"
)

//go:embed startup.js
var startupScript string

// Run only in an isolated temporary profile. The probe uses the same page,
// bridge, worker and system WebView2 as the interactive application.
func startupTest(w webview.WebView, profile, html string) error {
	folder := filepath.Join(profile, "測試圖庫")
	if err := os.Mkdir(folder, 0700); err != nil {
		return err
	}
	photo, err := os.Create(filepath.Join(folder, "範例.jpg"))
	if err != nil {
		return err
	}
	err = jpeg.Encode(photo, image.NewGray(image.Rect(0, 0, 32, 32)), nil)
	if closeErr := photo.Close(); closeErr != nil {
		return closeErr
	}
	if err != nil {
		return err
	}
	dir, err := json.Marshal(folder)
	if err != nil {
		return err
	}
	result := errors.New("window closed before the startup test completed")
	if err = w.Bind("startupReport", func(stage string) {
		log.Println("WebView2:", stage)
		switch {
		case stage == "passed":
			result = nil
			w.Dispatch(w.Terminate)
		case strings.HasPrefix(stage, "failed:"):
			result = errors.New(stage)
			w.Dispatch(w.Terminate)
		}
	}); err != nil {
		return err
	}
	script := strings.Replace(startupScript, "__TEST_DIRECTORY__", string(dir), 1)
	timer := time.AfterFunc(75*time.Second, func() {
		w.Dispatch(func() {
			result = errors.New("startup test timed out")
			w.Terminate()
		})
	})
	defer timer.Stop()
	w.SetHtml(strings.Replace(html, "</body>", "<script>"+script+"</script></body>", 1))
	w.Run()
	return result
}
