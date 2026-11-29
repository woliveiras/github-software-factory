package main

import (
	"flag"
	"log"
	"net/http"
	"time"

	"example.com/github-software-factory/internal/todo"
)

func main() {
	addr := flag.String("addr", "127.0.0.1:8080", "HTTP listen address")
	flag.Parse()
	server := &http.Server{
		Addr:              *addr,
		Handler:           todo.NewHandler(),
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       10 * time.Second,
		WriteTimeout:      10 * time.Second,
	}
	log.Printf("Listening on %s", *addr)
	log.Fatal(server.ListenAndServe())
}
