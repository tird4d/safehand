// Command gateway is the central job service: FHIR input, job states,
// leases, and the endpoints the desktop agents pull work from.
//
// Run (in WSL):
//
//	export GATEWAY_ADMIN_TOKEN=admin-dev GATEWAY_AGENT_TOKENS=pc-1=agent-dev
//	go run ./cmd/gateway -addr :8080 -db gateway.db
package main

import (
	"context"
	"errors"
	"flag"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"time"

	"safehand/gateway/internal/api"
	"safehand/gateway/internal/jobs"
)

func main() {
	addr := flag.String("addr", ":8080", "listen address")
	dbPath := flag.String("db", "gateway.db", "SQLite file")
	lease := flag.Duration("lease", 5*time.Minute, "lease length (extended by heartbeats)")
	deadline := flag.Duration("deadline", 2*time.Hour, "max time from job creation to done")
	checkEvery := flag.Duration("check-every", 15*time.Second, "how often to expire leases and deadlines")
	flag.Parse()

	log := slog.New(slog.NewJSONHandler(os.Stdout, nil))

	tokens, err := parseTokens(os.Getenv("GATEWAY_AGENT_TOKENS"))
	admin := os.Getenv("GATEWAY_ADMIN_TOKEN")
	if err != nil || len(tokens) == 0 || admin == "" {
		log.Error("set GATEWAY_ADMIN_TOKEN and GATEWAY_AGENT_TOKENS=device=token[,device=token...]")
		os.Exit(2)
	}

	store, err := jobs.Open(*dbPath, func() time.Time { return time.Now().UTC() })
	if err != nil {
		log.Error("open database", "error", err.Error())
		os.Exit(1)
	}
	defer store.Close()
	store.Lease, store.Deadline = *lease, *deadline

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	go checkLoop(ctx, store, *checkEvery, log)

	srv := &http.Server{Addr: *addr, ReadHeaderTimeout: 10 * time.Second,
		Handler: (&api.Server{Store: store, AgentTokens: tokens, AdminToken: admin, Log: log}).Handler()}
	go func() {
		<-ctx.Done()
		shutdown, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		srv.Shutdown(shutdown)
	}()
	log.Info("gateway listening", "addr", *addr, "agents", len(tokens))
	if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Error("server", "error", err.Error())
		os.Exit(1)
	}
}

// checkLoop regularly expires leases (agent went silent -> pending, with a
// state check) and deadlines (too slow -> needs_review).
func checkLoop(ctx context.Context, store *jobs.Store, every time.Duration, log *slog.Logger) {
	ticker := time.NewTicker(every)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			if n, err := store.ExpireLeases(); err != nil {
				log.Error("expire leases", "error", err.Error())
			} else if n > 0 {
				log.Warn("leases expired", "jobs", n)
			}
			if n, err := store.ExpireDeadlines(); err != nil {
				log.Error("expire deadlines", "error", err.Error())
			} else if n > 0 {
				log.Warn("deadlines exceeded", "jobs", n)
			}
		}
	}
}

// parseTokens reads "pc-1=token1,pc-2=token2" into token -> device.
func parseTokens(s string) (map[string]string, error) {
	out := map[string]string{}
	for _, pair := range strings.Split(s, ",") {
		if pair = strings.TrimSpace(pair); pair == "" {
			continue
		}
		device, token, ok := strings.Cut(pair, "=")
		if !ok || device == "" || token == "" {
			return nil, errors.New("bad token entry")
		}
		out[token] = device
	}
	return out, nil
}
