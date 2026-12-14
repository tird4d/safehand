package api

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"safehand/gateway/internal/jobs"
)

const (
	admin  = "admin-secret"
	agent1 = "token-pc-1"
	agent2 = "token-pc-2"
)

var letter = "Entlassbrief\nDiagnose: Pneumonie\nMit freundlichen Grüßen"

func fhirDoc(display string) string {
	return `{"resourceType":"DocumentReference","status":"current",
	 "type":{"coding":[{"system":"http://loinc.org","code":"18842-5"}]},
	 "subject":{"reference":"Patient/P-1042","display":"` + display + `"},
	 "content":[{"attachment":{"contentType":"text/plain","data":"` +
		base64.StdEncoding.EncodeToString([]byte(letter)) + `"}}]}`
}

type env struct {
	t   *testing.T
	srv *httptest.Server
	log *bytes.Buffer
}

func setup(t *testing.T) *env {
	store, err := jobs.Open(filepath.Join(t.TempDir(), "api.db"), time.Now)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { store.Close() })
	logs := &bytes.Buffer{}
	s := &Server{Store: store, AdminToken: admin,
		AgentTokens: map[string]string{agent1: "pc-1", agent2: "pc-2"},
		Log:         slog.New(slog.NewJSONHandler(logs, nil))}
	srv := httptest.NewServer(s.Handler())
	t.Cleanup(srv.Close)
	return &env{t, srv, logs}
}

// call sends a request and decodes a JSON answer into out (if not nil).
func (e *env) call(method, path, token, body string, out any) int {
	e.t.Helper()
	req, _ := http.NewRequest(method, e.srv.URL+path, strings.NewReader(body))
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		e.t.Fatal(err)
	}
	defer resp.Body.Close()
	if out != nil && resp.StatusCode < 300 && resp.StatusCode != http.StatusNoContent {
		if err := json.NewDecoder(resp.Body).Decode(out); err != nil {
			e.t.Fatal(err)
		}
	}
	return resp.StatusCode
}

func (e *env) create() string {
	var created struct{ ID string }
	code := e.call("POST", "/fhir/DocumentReference?target_kis=mini-kis&target_device=pc-1", admin, fhirDoc("Anna Müller"), &created)
	if code != http.StatusCreated {
		e.t.Fatalf("create: %d", code)
	}
	return created.ID
}

func TestFullLifecycle(t *testing.T) {
	e := setup(t)
	id := e.create()

	if code := e.call("POST", "/agent/jobs/claim", agent2, "", nil); code != http.StatusNoContent {
		t.Fatalf("pc-2 claim: %d (job is for pc-1)", code)
	}
	var job jobs.Job
	if code := e.call("POST", "/agent/jobs/claim", agent1, `{"device_id":"pc-1"}`, &job); code != http.StatusOK {
		t.Fatalf("claim: %d", code)
	}
	if job.ID != id || job.PatientName != "Anna Müller" || job.Letter != letter || job.Status != jobs.Running {
		t.Fatalf("unexpected job: %+v", job)
	}
	if code := e.call("POST", "/agent/jobs/"+id+"/heartbeat", agent1, "", nil); code != http.StatusNoContent {
		t.Fatalf("heartbeat: %d", code)
	}
	if code := e.call("POST", "/agent/jobs/"+id+"/result", agent2, `{"status":"done"}`, nil); code != http.StatusConflict {
		t.Fatalf("result from wrong device: %d", code)
	}
	if code := e.call("POST", "/agent/jobs/"+id+"/result", agent1,
		`{"status":"needs_review","reason":"step check_identity: exact verify failed"}`, nil); code != http.StatusNoContent {
		t.Fatalf("result: %d", code)
	}
	if code := e.call("POST", "/jobs/"+id+"/review", admin, `{"decision":"retry"}`, nil); code != http.StatusNoContent {
		t.Fatalf("review: %d", code)
	}
	var again jobs.Job
	e.call("POST", "/agent/jobs/claim", agent1, "", &again)
	if again.ID != id || again.Attempts != 2 || !again.ResumeNeedsStateCheck {
		t.Fatalf("retry claim: %+v", again)
	}
	e.call("POST", "/agent/jobs/"+id+"/result", agent1, `{"status":"done"}`, nil)

	var list []map[string]any
	e.call("GET", "/jobs", admin, "", &list)
	if len(list) != 1 || list[0]["status"] != "done" || list[0]["letter"] != nil {
		t.Fatalf("list: %v", list)
	}
	var m struct {
		JobsByStatus map[string]int `json:"jobs_by_status"`
	}
	e.call("GET", "/metrics", admin, "", &m)
	if m.JobsByStatus["done"] != 1 {
		t.Fatalf("metrics: %+v", m)
	}

	// The gateway logged the whole lifecycle without patient data.
	for _, phi := range []string{"Anna", "Müller", "Pneumonie", "Entlassbrief"} {
		if strings.Contains(e.log.String(), phi) {
			t.Errorf("PHI %q in logs", phi)
		}
	}
	if !strings.Contains(e.log.String(), id) {
		t.Error("job_id missing from logs")
	}
}

func TestInvalidFHIRCreatesNoJob(t *testing.T) {
	e := setup(t)
	if code := e.call("POST", "/fhir/DocumentReference?target_kis=mini-kis&target_device=pc-1", admin,
		fhirDoc(""), nil); code != http.StatusBadRequest {
		t.Fatalf("expected 400, got %d", code)
	}
	if code := e.call("POST", "/fhir/DocumentReference", admin, fhirDoc("Anna Müller"), nil); code != http.StatusBadRequest {
		t.Fatalf("missing target: expected 400, got %d", code)
	}
	var list []any
	e.call("GET", "/jobs", admin, "", &list)
	if len(list) != 0 {
		t.Fatalf("jobs were created: %v", list)
	}
}

func TestAuth(t *testing.T) {
	e := setup(t)
	id := e.create()
	cases := []struct {
		method, path, token string
		want                int
	}{
		{"GET", "/jobs", "", http.StatusUnauthorized},
		{"GET", "/jobs", agent1, http.StatusUnauthorized}, // agents are not admins
		{"POST", "/agent/jobs/claim", "", http.StatusUnauthorized},
		{"POST", "/agent/jobs/claim", admin, http.StatusUnauthorized},
		{"POST", "/agent/jobs/claim", "wrong", http.StatusUnauthorized},
		{"GET", "/jobs/" + id, admin, http.StatusOK},
		{"GET", "/jobs/JOB-00000000", admin, http.StatusNotFound},
	}
	for _, c := range cases {
		if code := e.call(c.method, c.path, c.token, "", nil); code != c.want {
			t.Errorf("%s %s with %q: got %d, want %d", c.method, c.path, c.token, code, c.want)
		}
	}
	if code := e.call("POST", "/agent/jobs/claim", agent1, `{"device_id":"pc-2"}`, nil); code != http.StatusForbidden {
		t.Errorf("claim for another device: got %d", code)
	}
}
