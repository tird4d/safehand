// Command gateway is the central job service: FHIR input, job states,
// leases, and the endpoints the desktop agents pull work from.
//
// Run (in WSL):
//
//	cp .env.example .env    # once; then change the tokens in .env
//	go run ./cmd/gateway -addr :8080 -db gateway.db
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io/fs"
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
	envFile := flag.String("env", ".env", "KEY=VALUE file with the tokens (variables already set win)")
	flag.Parse()

	log := slog.New(slog.NewJSONHandler(os.Stdout, nil))
	if err := loadEnvFile(*envFile); err != nil {
		log.Error("read env file", "error", err.Error())
		os.Exit(2)
	}

	tokens, err := parseTokens(os.Getenv("GATEWAY_AGENT_TOKENS"))
	admin := os.Getenv("GATEWAY_ADMIN_TOKEN")
	if err != nil || len(tokens) == 0 || admin == "" {
		log.Error("set GATEWAY_ADMIN_TOKEN and GATEWAY_AGENT_TOKENS=device=token[,device=token...] (in .env, see .env.example)")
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

// loadEnvFile sets environment variables from a KEY=VALUE file (.env), so
// tokens are not typed on the command line or kept in shell history.
// A variable that is already set wins: the shell can override the file.
// A missing file is fine (the variables may come from the environment).
func loadEnvFile(path string) error {
	data, err := os.ReadFile(path)
	if errors.Is(err, fs.ErrNotExist) {
		return nil
	}
	if err != nil {
		return err
	}
	for i, line := range strings.Split(string(data), "\n") {
		line = strings.TrimSpace(line) // also removes \r from Windows line ends
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		key, value, ok := strings.Cut(line, "=") // first "=" only: values may contain "="
		key = strings.TrimSpace(strings.TrimPrefix(key, "export "))
		if !ok || key == "" {
			return fmt.Errorf("%s line %d: want KEY=VALUE", path, i+1)
		}
		value = strings.Trim(strings.TrimSpace(value), `"'`)
		if _, set := os.LookupEnv(key); !set {
			os.Setenv(key, value)
		}
	}
	return nil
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
