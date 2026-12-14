// Package api is the gateway's HTTP interface.
//
// Pull, not push: hospital PCs sit behind firewalls, so the agent opens an
// outbound connection and asks for work. The gateway never calls the agent.
package api

import (
	"crypto/subtle"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"strings"
	"time"

	"safehand/gateway/internal/fhir"
	"safehand/gateway/internal/jobs"
)

// Server holds what the handlers need.
type Server struct {
	Store *jobs.Store
	// AgentTokens maps a token to the device it belongs to. The token decides
	// which device a caller is: an agent cannot claim another PC's jobs.
	AgentTokens map[string]string
	// AdminToken protects FHIR input, the review endpoints and metrics.
	// (Production: mTLS for agents, OAuth for people. See README.)
	AdminToken string
	Log        *slog.Logger
}

// Handler returns all routes.
func (s *Server) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(http.StatusOK) })

	mux.HandleFunc("POST /fhir/DocumentReference", s.admin(s.createFromFHIR))
	mux.HandleFunc("GET /jobs", s.admin(s.listJobs))
	mux.HandleFunc("GET /jobs/{id}", s.admin(s.getJob))
	mux.HandleFunc("POST /jobs/{id}/review", s.admin(s.review))
	mux.HandleFunc("GET /metrics", s.admin(s.metrics))

	mux.HandleFunc("POST /agent/jobs/claim", s.agent(s.claim))
	mux.HandleFunc("POST /agent/jobs/{id}/heartbeat", s.agent(s.heartbeat))
	mux.HandleFunc("POST /agent/jobs/{id}/result", s.agent(s.result))
	return s.logRequests(mux)
}

// ---------- input ----------

func (s *Server) createFromFHIR(w http.ResponseWriter, r *http.Request) {
	// Where the letter must be entered. In production the gateway would
	// look this up from the hospital's routing config (ward -> PC).
	kis, device := r.URL.Query().Get("target_kis"), r.URL.Query().Get("target_device")
	if kis == "" || device == "" {
		httpError(w, http.StatusBadRequest, "target_kis and target_device are required")
		return
	}
	body, err := io.ReadAll(io.LimitReader(r.Body, 1<<20))
	if err != nil {
		httpError(w, http.StatusBadRequest, "cannot read body")
		return
	}
	letter, err := fhir.Parse(body)
	if err != nil {
		httpError(w, http.StatusBadRequest, err.Error()) // invalid: no job is created
		return
	}
	j, err := s.Store.Create(jobs.Job{
		JobType: letter.JobType, TargetKIS: kis, TargetDevice: device,
		PatientID: letter.PatientID, PatientName: letter.PatientName, Letter: letter.Text,
	})
	if err != nil {
		s.fail(w, err)
		return
	}
	s.Log.Info("job created", "job_id", j.ID, "target_kis", kis, "target_device", device)
	writeJSON(w, http.StatusCreated, map[string]any{"id": j.ID, "status": j.Status})
}

// ---------- agent ----------

func (s *Server) claim(w http.ResponseWriter, r *http.Request, device string) {
	// The body may name a device_id; it must be the token's own device.
	var req struct {
		DeviceID string `json:"device_id"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil && !errors.Is(err, io.EOF) {
		httpError(w, http.StatusBadRequest, "invalid JSON")
		return
	}
	if req.DeviceID != "" && req.DeviceID != device {
		httpError(w, http.StatusForbidden, "device_id does not match the token")
		return
	}
	j, err := s.Store.Claim(device)
	if err != nil {
		s.fail(w, err)
		return
	}
	if j == nil {
		w.WriteHeader(http.StatusNoContent) // no work right now
		return
	}
	s.Log.Info("job claimed", "job_id", j.ID, "device", device, "attempt", j.Attempts,
		"resume_needs_state_check", j.ResumeNeedsStateCheck)
	writeJSON(w, http.StatusOK, j)
}

func (s *Server) heartbeat(w http.ResponseWriter, r *http.Request, device string) {
	if err := s.Store.Heartbeat(r.PathValue("id"), device); err != nil {
		s.fail(w, err)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

func (s *Server) result(w http.ResponseWriter, r *http.Request, device string) {
	var req struct {
		Status jobs.Status `json:"status"`
		Reason string      `json:"reason"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		httpError(w, http.StatusBadRequest, "invalid JSON")
		return
	}
	id := r.PathValue("id")
	if err := s.Store.Report(id, device, req.Status, req.Reason); err != nil {
		s.fail(w, err)
		return
	}
	// The reason comes from the agent, which never puts PHI into it.
	s.Log.Info("job result", "job_id", id, "device", device, "status", req.Status, "reason", req.Reason)
	w.WriteHeader(http.StatusNoContent)
}

// ---------- review ----------

// jobSummary is a job without the letter text, for lists.
type jobSummary struct {
	ID                    string      `json:"id"`
	Status                jobs.Status `json:"status"`
	TargetKIS             string      `json:"target_kis"`
	TargetDevice          string      `json:"target_device"`
	PatientID             string      `json:"patient_id"`
	Attempts              int         `json:"attempts"`
	LastError             string      `json:"last_error,omitempty"`
	ResumeNeedsStateCheck bool        `json:"resume_needs_state_check"`
	UpdatedAt             time.Time   `json:"updated_at"`
}

func (s *Server) listJobs(w http.ResponseWriter, r *http.Request) {
	all, err := s.Store.List()
	if err != nil {
		s.fail(w, err)
		return
	}
	out := make([]jobSummary, 0, len(all))
	for _, j := range all {
		out = append(out, jobSummary{ID: j.ID, Status: j.Status, TargetKIS: j.TargetKIS,
			TargetDevice: j.TargetDevice, PatientID: j.PatientID, Attempts: j.Attempts,
			LastError: j.LastError, ResumeNeedsStateCheck: j.ResumeNeedsStateCheck, UpdatedAt: j.UpdatedAt})
	}
	writeJSON(w, http.StatusOK, out)
}

func (s *Server) getJob(w http.ResponseWriter, r *http.Request) {
	j, err := s.Store.Get(r.PathValue("id"))
	if err != nil {
		s.fail(w, err)
		return
	}
	writeJSON(w, http.StatusOK, j)
}

func (s *Server) review(w http.ResponseWriter, r *http.Request) {
	var req struct {
		Decision string `json:"decision"` // retry | done | cancel
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		httpError(w, http.StatusBadRequest, "invalid JSON")
		return
	}
	id := r.PathValue("id")
	if err := s.Store.Review(id, req.Decision); err != nil {
		s.fail(w, err)
		return
	}
	s.Log.Info("job reviewed", "job_id", id, "decision", req.Decision)
	w.WriteHeader(http.StatusNoContent)
}

func (s *Server) metrics(w http.ResponseWriter, r *http.Request) {
	counts, err := s.Store.CountByStatus()
	if err != nil {
		s.fail(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"jobs_by_status": counts})
}

// ---------- auth ----------

func bearer(r *http.Request) string {
	token, _ := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
	return token
}

// same compares tokens in constant time, so response time does not leak
// how many characters were right.
func same(a, b string) bool { return subtle.ConstantTimeCompare([]byte(a), []byte(b)) == 1 }

func (s *Server) admin(h http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if s.AdminToken == "" || !same(bearer(r), s.AdminToken) {
			httpError(w, http.StatusUnauthorized, "admin token required")
			return
		}
		h(w, r)
	}
}

func (s *Server) agent(h func(http.ResponseWriter, *http.Request, string)) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		token := bearer(r)
		for t, device := range s.AgentTokens {
			if token != "" && same(token, t) {
				h(w, r, device)
				return
			}
		}
		httpError(w, http.StatusUnauthorized, "agent token required")
	}
}

// ---------- helpers ----------

// fail maps store errors to HTTP status codes.
func (s *Server) fail(w http.ResponseWriter, err error) {
	switch {
	case errors.Is(err, jobs.ErrNotFound):
		httpError(w, http.StatusNotFound, err.Error())
	case errors.Is(err, jobs.ErrConflict):
		httpError(w, http.StatusConflict, err.Error())
	default:
		s.Log.Error("internal error", "error", err.Error())
		httpError(w, http.StatusInternalServerError, "internal error")
	}
}

func httpError(w http.ResponseWriter, code int, msg string) {
	writeJSON(w, code, map[string]string{"error": msg})
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	json.NewEncoder(w).Encode(v)
}

// statusRecorder remembers the status code a handler wrote, for the log.
type statusRecorder struct {
	http.ResponseWriter
	code int
}

func (r *statusRecorder) WriteHeader(code int) {
	r.code = code
	r.ResponseWriter.WriteHeader(code)
}

// logRequests writes one JSON log line per request: method, route pattern
// (not the raw URL), status and duration. No bodies: they contain PHI.
func (s *Server) logRequests(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		rec := &statusRecorder{ResponseWriter: w, code: http.StatusOK}
		next.ServeHTTP(rec, r)
		s.Log.Info("request", "method", r.Method, "route", r.Pattern, "job_id", r.PathValue("id"),
			"status", rec.code, "duration_ms", time.Since(start).Milliseconds())
	})
}
