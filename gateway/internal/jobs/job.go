// Package jobs holds the job model, its state machine and its storage.
package jobs

import (
	"errors"
	"time"
)

// Status is where a job is in its life.
type Status string

const (
	Pending     Status = "pending"      // waiting for an agent
	Running     Status = "running"      // claimed by an agent, lease active
	Done        Status = "done"         // letter is in the KIS
	Failed      Status = "failed"       // broken job or flow (a config bug)
	NeedsReview Status = "needs_review" // the agent was unsure: a human decides
	Cancelled   Status = "cancelled"    // a human decided not to do it
)

// transitions is the whole state machine. Anything not listed is refused.
//
//	pending      -> running                          (agent claims)
//	running      -> done | failed | needs_review     (agent reports)
//	running      -> pending                          (lease expired)
//	pending      -> needs_review                     (deadline exceeded)
//	running      -> needs_review                     (deadline exceeded)
//	needs_review -> pending | done | cancelled       (human review)
var transitions = map[Status][]Status{
	Pending:     {Running, NeedsReview},
	Running:     {Done, Failed, NeedsReview, Pending},
	NeedsReview: {Pending, Done, Cancelled},
}

// CanMove reports whether the state machine allows from -> to.
func CanMove(from, to Status) bool {
	for _, s := range transitions[from] {
		if s == to {
			return true
		}
	}
	return false
}

// Job is one discharge letter to enter into one KIS on one device.
// PatientName and Letter are PHI: they are stored and returned to the
// agent, but never logged.
type Job struct {
	ID           string `json:"id"`
	JobType      string `json:"job_type"`
	TargetKIS    string `json:"target_kis"`
	TargetDevice string `json:"target_device"`
	PatientID    string `json:"patient_id"`
	PatientName  string `json:"patient_name"`
	Letter       string `json:"letter"`

	Status         Status     `json:"status"`
	LeaseOwner     string     `json:"lease_owner,omitempty"`
	LeaseExpiresAt *time.Time `json:"lease_expires_at,omitempty"`
	Attempts       int        `json:"attempts"`
	DeadlineAt     time.Time  `json:"deadline_at"`
	LastError      string     `json:"last_error,omitempty"`
	// Set when a lease expired: the agent may have been half-way through,
	// so it must look at the real KIS state before writing anything.
	ResumeNeedsStateCheck bool `json:"resume_needs_state_check"`

	CreatedAt time.Time `json:"created_at"`
	UpdatedAt time.Time `json:"updated_at"`
}

// Errors the API turns into HTTP status codes.
var (
	ErrNotFound = errors.New("job not found")
	// ErrConflict: the job is not in a state that allows this, or the
	// caller does not hold its lease (e.g. a late result after expiry).
	ErrConflict = errors.New("job state does not allow this")
)
