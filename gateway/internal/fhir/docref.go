// Package fhir turns a FHIR DocumentReference (a discharge letter) into the
// fields of a job. Only the few fields we need are read; everything else in
// the resource is ignored.
package fhir

import (
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"unicode/utf8"
)

// LOINC 18842-5 = "Discharge summary": the only document type we accept.
const dischargeSummaryLOINC = "18842-5"

// DocumentReference: just the parts of the FHIR resource we read.
type DocumentReference struct {
	ResourceType string `json:"resourceType"`
	Status       string `json:"status"`
	Type         struct {
		Coding []struct {
			System string `json:"system"`
			Code   string `json:"code"`
		} `json:"coding"`
	} `json:"type"`
	Subject struct {
		Reference string `json:"reference"` // "Patient/P-1042"
		Display   string `json:"display"`   // "Anna Müller"
	} `json:"subject"`
	Content []struct {
		Attachment struct {
			ContentType string `json:"contentType"`
			Data        string `json:"data"` // base64
		} `json:"attachment"`
	} `json:"content"`
}

// Letter is what a job needs from the document.
type Letter struct {
	JobType     string
	PatientID   string
	PatientName string
	Text        string
}

// ErrInvalid wraps every validation problem (-> HTTP 400). Messages name the
// field, never its value: the value may be PHI.
var ErrInvalid = errors.New("invalid DocumentReference")

func invalid(format string, args ...any) error {
	return fmt.Errorf("%w: %s", ErrInvalid, fmt.Sprintf(format, args...))
}

// Parse reads and validates a DocumentReference.
func Parse(body []byte) (Letter, error) {
	var d DocumentReference
	if err := json.Unmarshal(body, &d); err != nil {
		return Letter{}, invalid("not valid JSON")
	}
	if d.ResourceType != "DocumentReference" {
		return Letter{}, invalid("resourceType must be DocumentReference")
	}
	if d.Status != "current" {
		return Letter{}, invalid("status must be current")
	}
	if !isDischargeSummary(d) {
		return Letter{}, invalid("type must be LOINC %s (discharge summary)", dischargeSummaryLOINC)
	}

	id, ok := strings.CutPrefix(d.Subject.Reference, "Patient/")
	if !ok || id == "" || strings.ContainsAny(id, " /\t\n") {
		return Letter{}, invalid("subject.reference must be Patient/<id>")
	}
	name := strings.TrimSpace(d.Subject.Display)
	if name == "" {
		// The agent checks the name on screen: without it, no identity check.
		return Letter{}, invalid("subject.display (patient name) is required")
	}

	if len(d.Content) == 0 {
		return Letter{}, invalid("content[0] is required")
	}
	att := d.Content[0].Attachment
	if att.ContentType != "" && !strings.HasPrefix(att.ContentType, "text/plain") {
		return Letter{}, invalid("content[0].attachment.contentType must be text/plain")
	}
	raw, err := base64.StdEncoding.DecodeString(att.Data)
	if err != nil {
		return Letter{}, invalid("content[0].attachment.data is not valid base64")
	}
	if !utf8.Valid(raw) || strings.TrimSpace(string(raw)) == "" {
		return Letter{}, invalid("content[0].attachment.data must be non-empty UTF-8 text")
	}

	return Letter{JobType: "discharge_letter", PatientID: id, PatientName: name, Text: string(raw)}, nil
}

func isDischargeSummary(d DocumentReference) bool {
	for _, c := range d.Type.Coding {
		if c.System == "http://loinc.org" && c.Code == dischargeSummaryLOINC {
			return true
		}
	}
	return false
}
