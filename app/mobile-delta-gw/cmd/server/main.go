package main

import (
	"context"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"syscall"
	"time"

	gw "example.com/hybrid-stock-omnichannel-suite/app/mobile-delta-gw"
)

func main() {
	port := 8081
	if v := os.Getenv("PORT"); v != "" {
		if parsed, err := strconv.Atoi(v); err == nil && parsed > 0 {
			port = parsed
		}
	}
	maxQueue := gw.DefaultMaxQueue
	if v := os.Getenv("MAX_QUEUE"); v != "" {
		if parsed, err := strconv.Atoi(v); err == nil && parsed > 0 {
			maxQueue = parsed
		}
	}

	var pusher gw.FCMPusher
	if os.Getenv("FCM_FAULT_503") == "true" {
		pusher = &gw.HTTPFCMPusher{Fault503: true}
	} else if ep := os.Getenv("FCM_ENDPOINT"); ep != "" {
		pusher = &gw.HTTPFCMPusher{Endpoint: ep}
	}

	gateway := gw.NewGateway(gw.Config{
		Port:            port,
		MaxQueue:        maxQueue,
		MaxPayloadBytes: gw.DefaultMaxPayloadBytes,
		FCMPusher:       pusher,
	})

	srv := &http.Server{
		Addr:              fmt.Sprintf(":%d", port),
		Handler:           gateway.Handler(),
		ReadHeaderTimeout: 5 * time.Second,
	}

	go func() {
		log.Printf("mobile-delta-gw listening on :%d (max_queue=%d)", port, maxQueue)
		if err := srv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatalf("server error: %v", err)
		}
	}()

	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGINT, syscall.SIGTERM)
	<-stop

	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = srv.Shutdown(ctx)
}
