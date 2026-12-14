package jobs

import (
	"errors"
	"path/filepath"
	"regexp"
	"testing"
	"time"
)

// clock is a fake time source that only moves when a test says so.
type clock struct{ t time.Time }

func (c *clock) now() time.Time      { return c.t }
func (c *clock) add(d time.Duration) { c.t = c.t.Add(d) }

func newStore(t *testing.T) (*Store, *clock) {
	t.Helper()
	c := &clock{t: time.Date(2026, 12, 14, 9, 0, 0, 0, time.UTC)}
	s, err := Open(filepath.Join(t.TempDir(), "test.db"), c.now)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { s.Close() })
	return s, c
}

func newJob(t *testing.T, s *Store, device string) Job {
	t.Helper()
	j, err := s.Create(Job{JobType: "discharge_letter", TargetKIS: "mini-kis", TargetDevice: device,
		PatientID: "P-1042", PatientName: "Anna Müller", Letter: "Entlassbrief"})
	if err != nil {
		t.Fatal(err)
	}
	return j
}

func claim(t *testing.T, s *Store, device string) *Job {
	t.Helper()
	j, err := s.Claim(device)
	if err != nil {
		t.Fatal(err)
	}
	return j
}

func TestStateMachine(t *testing.T) {
	allowed := [][2]Status{{Pending, Running}, {Running, Done}, {Running, NeedsReview},
		{Running, Pending}, {NeedsReview, Pending}, {NeedsReview, Cancelled}}
	for _, m := range allowed {
		if !CanMove(m[0], m[1]) {
			t.Errorf("%s -> %s should be allowed", m[0], m[1])
		}
	}
	refused := [][2]Status{{Done, Pending}, {Pending, Done}, {Cancelled, Pending}, {Failed, Running}}
	for _, m := range refused {
		if CanMove(m[0], m[1]) {
			t.Errorf("%s -> %s should be refused", m[0], m[1])
		}
	}
}

func TestCreateGivesDigitOnlyID(t *testing.T) {
	s, _ := newStore(t)
	j := newJob(t, s, "pc-1")
	if !regexp.MustCompile(`^JOB-\d{8}$`).MatchString(j.ID) || j.Status != Pending {
		t.Fatalf("got %s %s", j.ID, j.Status)
	}
}

func TestClaimOnlyOwnDeviceOldestFirst(t *testing.T) {
	s, c := newStore(t)
	first := newJob(t, s, "pc-1")
	c.add(time.Second)
	newJob(t, s, "pc-1")
	if j := claim(t, s, "pc-2"); j != nil {
		t.Fatalf("pc-2 got a job for pc-1: %s", j.ID)
	}
	j := claim(t, s, "pc-1")
	if j.ID != first.ID || j.Status != Running || j.LeaseOwner != "pc-1" || j.Attempts != 1 {
		t.Fatalf("unexpected claim: %+v", j)
	}
}

func TestSameJobIsNeverClaimedTwice(t *testing.T) {
	s, _ := newStore(t)
	newJob(t, s, "pc-1")
	claim(t, s, "pc-1")
	if j := claim(t, s, "pc-1"); j != nil {
		t.Fatalf("claimed twice: %s", j.ID)
	}
}

func TestReportNeedsTheLease(t *testing.T) {
	s, _ := newStore(t)
	j := newJob(t, s, "pc-1")
	claim(t, s, "pc-1")
	if err := s.Report(j.ID, "pc-2", Done, ""); !errors.Is(err, ErrConflict) {
		t.Fatalf("other device could report: %v", err)
	}
	if err := s.Report(j.ID, "pc-1", Pending, ""); !errors.Is(err, ErrConflict) {
		t.Fatalf("agent could report pending: %v", err)
	}
	if err := s.Report(j.ID, "pc-1", NeedsReview, "step check_identity: exact verify failed"); err != nil {
		t.Fatal(err)
	}
	got, _ := s.Get(j.ID)
	if got.Status != NeedsReview || got.LastError == "" || got.LeaseOwner != "" {
		t.Fatalf("unexpected: %+v", got)
	}
}

func TestExpiredLeaseGoesBackToPendingWithStateCheck(t *testing.T) {
	s, c := newStore(t)
	j := newJob(t, s, "pc-1")
	claim(t, s, "pc-1")
	c.add(4 * time.Minute)
	if err := s.Heartbeat(j.ID, "pc-1"); err != nil { // extends to 9 min
		t.Fatal(err)
	}
	c.add(4 * time.Minute)
	if n, _ := s.ExpireLeases(); n != 0 {
		t.Fatal("lease expired despite heartbeat")
	}
	c.add(2 * time.Minute)
	if n, _ := s.ExpireLeases(); n != 1 {
		t.Fatal("lease did not expire")
	}
	got, _ := s.Get(j.ID)
	if got.Status != Pending || !got.ResumeNeedsStateCheck || got.LastError != "lease_expired" {
		t.Fatalf("unexpected: %+v", got)
	}
	// The old agent comes back late: its result must be refused.
	if err := s.Report(j.ID, "pc-1", Done, ""); !errors.Is(err, ErrConflict) {
		t.Fatalf("late result accepted: %v", err)
	}
}

func TestLateResultBeforeCheckerRunsIsRefused(t *testing.T) {
	s, c := newStore(t)
	j := newJob(t, s, "pc-1")
	claim(t, s, "pc-1")
	c.add(6 * time.Minute) // lease over, background checker has not run yet
	if err := s.Report(j.ID, "pc-1", Done, ""); !errors.Is(err, ErrConflict) {
		t.Fatalf("result with an expired lease accepted: %v", err)
	}
}

func TestDeadlineSendsToReview(t *testing.T) {
	s, c := newStore(t)
	j := newJob(t, s, "pc-1")
	c.add(2*time.Hour + time.Second)
	if n, _ := s.ExpireDeadlines(); n != 1 {
		t.Fatal("deadline not applied")
	}
	got, _ := s.Get(j.ID)
	if got.Status != NeedsReview || got.LastError != "deadline_exceeded" {
		t.Fatalf("unexpected: %+v", got)
	}
}

func TestReviewRetryDoneCancel(t *testing.T) {
	s, c := newStore(t)
	j := newJob(t, s, "pc-1")
	if err := s.Review(j.ID, "retry"); !errors.Is(err, ErrConflict) {
		t.Fatal("review allowed on a pending job")
	}
	claim(t, s, "pc-1")
	s.Report(j.ID, "pc-1", NeedsReview, "unknown popup on screen")
	c.add(time.Hour)
	if err := s.Review(j.ID, "retry"); err != nil {
		t.Fatal(err)
	}
	got, _ := s.Get(j.ID)
	if got.Status != Pending || !got.ResumeNeedsStateCheck || !got.DeadlineAt.Equal(c.now().Add(2*time.Hour)) {
		t.Fatalf("unexpected after retry: %+v", got)
	}
	if err := s.Review("JOB-00000000", "done"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("expected not found, got %v", err)
	}
}

func TestCountByStatus(t *testing.T) {
	s, _ := newStore(t)
	newJob(t, s, "pc-1")
	newJob(t, s, "pc-1")
	claim(t, s, "pc-1")
	counts, err := s.CountByStatus()
	if err != nil || counts[Pending] != 1 || counts[Running] != 1 {
		t.Fatalf("got %v %v", counts, err)
	}
}
