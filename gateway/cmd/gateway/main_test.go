package main

import (
	"os"
	"path/filepath"
	"testing"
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
