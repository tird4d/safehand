package jobs

import (
	"crypto/rand"
	"database/sql"
	"errors"
	"fmt"
	"math/big"
	"time"

	_ "modernc.org/sqlite" // pure-Go SQLite driver (no C compiler needed)
)

const schema = `
CREATE TABLE IF NOT EXISTS jobs (
	id                       TEXT PRIMARY KEY,
	job_type                 TEXT NOT NULL,
	target_kis               TEXT NOT NULL,
	target_device            TEXT NOT NULL,
	patient_id               TEXT NOT NULL,
	patient_name             TEXT NOT NULL,
	letter                   TEXT NOT NULL,
	status                   TEXT NOT NULL,
	lease_owner              TEXT NOT NULL DEFAULT '',
	lease_expires_at         INTEGER,          -- unix seconds, NULL = no lease
	attempts                 INTEGER NOT NULL DEFAULT 0,
	deadline_at              INTEGER NOT NULL,
	last_error               TEXT NOT NULL DEFAULT '',
	resume_needs_state_check INTEGER NOT NULL DEFAULT 0,
	created_at               INTEGER NOT NULL,
	updated_at               INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_claim ON jobs (target_device, status, created_at);
`

const columns = `id, job_type, target_kis, target_device, patient_id, patient_name, letter,
	status, lease_owner, lease_expires_at, attempts, deadline_at, last_error,
	resume_needs_state_check, created_at, updated_at`

// Store keeps jobs in SQLite.
type Store struct {
	db       *sql.DB
	now      func() time.Time // injectable, so tests can move time forward
	Lease    time.Duration    // how long a claim is valid without a heartbeat
	Deadline time.Duration    // how long a job may take from creation
}

// Open opens (or creates) the database.
func Open(path string, now func() time.Time) (*Store, error) {
	db, err := sql.Open("sqlite", path)
	if err != nil {
		return nil, err
	}
	// One connection: every read-modify-write runs one after the other, so
	// two agents can never claim the same job. Plenty for a hospital's agents.
	db.SetMaxOpenConns(1)
	if _, err := db.Exec(schema); err != nil {
		db.Close()
		return nil, err
	}
	return &Store{db: db, now: now, Lease: 5 * time.Minute, Deadline: 2 * time.Hour}, nil
}

func (s *Store) Close() error { return s.db.Close() }

// Create stores a new pending job and returns it with its ID.
func (s *Store) Create(j Job) (Job, error) {
	now := s.now()
	j.Status = Pending
	j.DeadlineAt = now.Add(s.Deadline)
	j.CreatedAt, j.UpdatedAt = now, now
	for try := 0; try < 5; try++ {
		j.ID = newID()
		_, err := s.db.Exec(`INSERT INTO jobs (`+columns+`) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`,
			j.ID, j.JobType, j.TargetKIS, j.TargetDevice, j.PatientID, j.PatientName, j.Letter,
			j.Status, "", nil, 0, j.DeadlineAt.Unix(), "", false, now.Unix(), now.Unix())
		if err == nil {
			return j, nil
		}
		if _, getErr := s.Get(j.ID); getErr != nil { // not a duplicate ID: a real error
			return Job{}, err
		}
	}
	return Job{}, errors.New("could not find a free job ID")
}

// newID returns "JOB-" + 8 random digits. Digits only, because the agent
// reads the ID back from the screen with OCR, which confuses letters and
// digits (S/5, B/8, O/0). Random, not sequential: JOB-1001 and JOB-1002
// differ by one character, which the agent's OCR check treats as "maybe
// the same job".
func newID() string {
	n, err := rand.Int(rand.Reader, big.NewInt(100_000_000))
	if err != nil {
		panic(err) // the OS random source failed: nothing sensible to do
	}
	return fmt.Sprintf("JOB-%08d", n.Int64())
}

// Get returns one job.
func (s *Store) Get(id string) (Job, error) {
	j, err := scanJob(s.db.QueryRow(`SELECT `+columns+` FROM jobs WHERE id = ?`, id))
	if errors.Is(err, sql.ErrNoRows) {
		return Job{}, ErrNotFound
	}
	return j, err
}

// List returns all jobs, newest first.
func (s *Store) List() ([]Job, error) {
	rows, err := s.db.Query(`SELECT ` + columns + ` FROM jobs ORDER BY created_at DESC, id`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []Job
	for rows.Next() {
		j, err := scanJob(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, j)
	}
	return out, rows.Err()
}

// Claim gives the oldest pending job for this device to its agent, with a
// lease. Returns nil if there is no work.
func (s *Store) Claim(device string) (*Job, error) {
	now := s.now()
	var id string
	err := s.db.QueryRow(`SELECT id FROM jobs WHERE status = ? AND target_device = ?
		ORDER BY created_at, id LIMIT 1`, Pending, device).Scan(&id)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	// "AND status = pending" again: with one connection nobody can change it
	// in between, but the condition keeps the update correct on its own.
	_, err = s.db.Exec(`UPDATE jobs SET status = ?, lease_owner = ?, lease_expires_at = ?,
		attempts = attempts + 1, updated_at = ? WHERE id = ? AND status = ?`,
		Running, device, now.Add(s.Lease).Unix(), now.Unix(), id, Pending)
	if err != nil {
		return nil, err
	}
	j, err := s.Get(id)
	return &j, err
}

// Heartbeat extends the lease. Only the lease owner can do this, and only
// while the lease is still valid.
func (s *Store) Heartbeat(id, device string) error {
	now := s.now()
	res, err := s.db.Exec(`UPDATE jobs SET lease_expires_at = ?, updated_at = ?
		WHERE id = ? AND status = ? AND lease_owner = ? AND lease_expires_at > ?`,
		now.Add(s.Lease).Unix(), now.Unix(), id, Running, device, now.Unix())
	return s.checkChanged(res, err, id)
}

// Report stores the agent's result. Refused if the caller does not hold a
// valid lease: a late result after the lease expired could belong to a run
// that another agent has taken over.
func (s *Store) Report(id, device string, status Status, reason string) error {
	if status == Pending || !CanMove(Running, status) {
		return fmt.Errorf("%w: an agent cannot report %q", ErrConflict, status)
	}
	now := s.now()
	res, err := s.db.Exec(`UPDATE jobs SET status = ?, last_error = ?, lease_owner = '',
		lease_expires_at = NULL, updated_at = ?
		WHERE id = ? AND status = ? AND lease_owner = ? AND lease_expires_at > ?`,
		status, reason, now.Unix(), id, Running, device, now.Unix())
	return s.checkChanged(res, err, id)
}

// Review applies a human decision to a job in needs_review:
// "retry" -> pending, "done" -> done, "cancel" -> cancelled.
func (s *Store) Review(id, decision string) error {
	to, ok := map[string]Status{"retry": Pending, "done": Done, "cancel": Cancelled}[decision]
	if !ok {
		return fmt.Errorf("%w: unknown decision %q", ErrConflict, decision)
	}
	now := s.now()
	// A retry gets a new deadline and must check the KIS first: the earlier
	// run may have stopped half-way.
	deadline, resume := now.Add(s.Deadline).Unix(), to == Pending
	res, err := s.db.Exec(`UPDATE jobs SET status = ?, resume_needs_state_check = ?,
		deadline_at = CASE WHEN ? THEN ? ELSE deadline_at END, updated_at = ?
		WHERE id = ? AND status = ?`,
		to, resume, resume, deadline, now.Unix(), id, NeedsReview)
	return s.checkChanged(res, err, id)
}

// ExpireLeases puts running jobs whose agent stopped sending heartbeats back
// to pending. Not a blind re-run: the flag makes the next agent check the KIS
// state first. Returns how many jobs were changed.
func (s *Store) ExpireLeases() (int64, error) {
	now := s.now().Unix()
	res, err := s.db.Exec(`UPDATE jobs SET status = ?, resume_needs_state_check = 1,
		last_error = 'lease_expired', lease_owner = '', lease_expires_at = NULL, updated_at = ?
		WHERE status = ? AND lease_expires_at <= ?`, Pending, now, Running, now)
	return affected(res, err)
}

// ExpireDeadlines sends jobs that took too long to human review.
func (s *Store) ExpireDeadlines() (int64, error) {
	now := s.now().Unix()
	res, err := s.db.Exec(`UPDATE jobs SET status = ?, last_error = 'deadline_exceeded',
		lease_owner = '', lease_expires_at = NULL, updated_at = ?
		WHERE status IN (?, ?) AND deadline_at <= ?`, NeedsReview, now, Pending, Running, now)
	return affected(res, err)
}

// CountByStatus is for metrics: how many jobs are in each status.
func (s *Store) CountByStatus() (map[Status]int, error) {
	rows, err := s.db.Query(`SELECT status, COUNT(*) FROM jobs GROUP BY status`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := map[Status]int{}
	for rows.Next() {
		var st Status
		var n int
		if err := rows.Scan(&st, &n); err != nil {
			return nil, err
		}
		out[st] = n
	}
	return out, rows.Err()
}

// ---------- helpers ----------

// checkChanged turns "0 rows updated" into the right error.
func (s *Store) checkChanged(res sql.Result, err error, id string) error {
	n, err := affected(res, err)
	if err != nil || n > 0 {
		return err
	}
	if _, err := s.Get(id); err != nil {
		return err // ErrNotFound
	}
	return ErrConflict
}

func affected(res sql.Result, err error) (int64, error) {
	if err != nil {
		return 0, err
	}
	return res.RowsAffected()
}

type scanner interface{ Scan(dest ...any) error }

func scanJob(row scanner) (Job, error) {
	var j Job
	var lease sql.NullInt64
	var deadline, created, updated int64
	err := row.Scan(&j.ID, &j.JobType, &j.TargetKIS, &j.TargetDevice, &j.PatientID,
		&j.PatientName, &j.Letter, &j.Status, &j.LeaseOwner, &lease, &j.Attempts,
		&deadline, &j.LastError, &j.ResumeNeedsStateCheck, &created, &updated)
	if err != nil {
		return Job{}, err
	}
	if lease.Valid {
		t := time.Unix(lease.Int64, 0).UTC()
		j.LeaseExpiresAt = &t
	}
	j.DeadlineAt = time.Unix(deadline, 0).UTC()
	j.CreatedAt, j.UpdatedAt = time.Unix(created, 0).UTC(), time.Unix(updated, 0).UTC()
	return j, nil
}
