package main

import (
	"flag"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestLoadEnvFile(t *testing.T) {
	path := filepath.Join(t.TempDir(), ".env")
	content := "# tokens\r\nGATEWAY_TEST_A=one\r\n\r\nexport GATEWAY_TEST_B=\"pc-1=agent-dev\"\nGATEWAY_TEST_C=from-file\n"
	if err := os.WriteFile(path, []byte(content), 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("GATEWAY_TEST_C", "from-shell") // already set: must win over the file
	os.Unsetenv("GATEWAY_TEST_A")
	os.Unsetenv("GATEWAY_TEST_B")
	t.Cleanup(func() { os.Unsetenv("GATEWAY_TEST_A"); os.Unsetenv("GATEWAY_TEST_B") })

	if err := loadEnvFile(path); err != nil {
		t.Fatal(err)
	}
	for key, want := range map[string]string{
		"GATEWAY_TEST_A": "one",            // Windows line ends are fine
		"GATEWAY_TEST_B": "pc-1=agent-dev", // "export", quotes, and "=" inside the value
		"GATEWAY_TEST_C": "from-shell",
	} {
		if got := os.Getenv(key); got != want {
			t.Errorf("%s = %q, want %q", key, got, want)
		}
	}
}

func TestLoadEnvFileMissingIsFineBadLineIsNot(t *testing.T) {
	dir := t.TempDir()
	if err := loadEnvFile(filepath.Join(dir, "nope.env")); err != nil {
		t.Errorf("missing file: %v", err)
	}
	bad := filepath.Join(dir, "bad.env")
	os.WriteFile(bad, []byte("JUST_A_WORD\n"), 0o600)
	if err := loadEnvFile(bad); err == nil {
		t.Error("a line without = must be an error")
	}
}

func TestFlagsFromEnv(t *testing.T) {
	flags := flag.NewFlagSet("test", flag.ContinueOnError)
	addr := flags.String("addr", ":8080", "")
	db := flags.String("db", "gateway.db", "")
	lease := flags.Duration("lease", 5*time.Minute, "")
	deadline := flags.Duration("deadline", 2*time.Hour, "")
	if err := flags.Parse([]string{"-db", "from-flag.db"}); err != nil {
		t.Fatal(err)
	}
	t.Setenv("GATEWAY_TEST_ADDR", "127.0.0.1:9090")
	t.Setenv("GATEWAY_TEST_DB", "from-env.db")
	t.Setenv("GATEWAY_TEST_LEASE", "90s")
	settings := map[string]string{"addr": "GATEWAY_TEST_ADDR", "db": "GATEWAY_TEST_DB",
		"lease": "GATEWAY_TEST_LEASE", "deadline": "GATEWAY_TEST_UNSET"}

	if err := flagsFromEnv(flags, settings); err != nil {
		t.Fatal(err)
	}
	if *addr != "127.0.0.1:9090" || *lease != 90*time.Second {
		t.Errorf("env not applied: addr=%q lease=%v", *addr, *lease)
	}
	if *db != "from-flag.db" {
		t.Errorf("a flag must win over the env: db=%q", *db)
	}
	if *deadline != 2*time.Hour {
		t.Errorf("unset variable must keep the default: deadline=%v", *deadline)
	}

	// A fresh flag set: flags.Set marks a flag as given, so a second call would skip it.
	fresh := flag.NewFlagSet("test", flag.ContinueOnError)
	fresh.Duration("lease", 5*time.Minute, "")
	t.Setenv("GATEWAY_TEST_LEASE", "five minutes")
	if err := flagsFromEnv(fresh, map[string]string{"lease": "GATEWAY_TEST_LEASE"}); err == nil {
		t.Error("a bad duration must be an error")
	}
}
