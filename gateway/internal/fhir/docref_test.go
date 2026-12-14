package fhir

import (
	"encoding/base64"
	"errors"
	"strings"
	"testing"
)

func doc(reference, display, data string) string {
	return `{
	  "resourceType": "DocumentReference",
	  "status": "current",
	  "type": {"coding": [{"system": "http://loinc.org", "code": "18842-5"}]},
	  "subject": {"reference": "` + reference + `", "display": "` + display + `"},
	  "content": [{"attachment": {"contentType": "text/plain; charset=utf-8", "data": "` + data + `"}}]
	}`
}

var letterB64 = base64.StdEncoding.EncodeToString([]byte("Entlassbrief\nMit freundlichen Grüßen"))

func TestParseValid(t *testing.T) {
	l, err := Parse([]byte(doc("Patient/P-1042", "Anna Müller", letterB64)))
	if err != nil {
		t.Fatal(err)
	}
	if l.PatientID != "P-1042" || l.PatientName != "Anna Müller" || !strings.Contains(l.Text, "Grüßen") ||
		l.JobType != "discharge_letter" {
		t.Fatalf("unexpected: %+v", l)
	}
}

func TestParseRejects(t *testing.T) {
	cases := map[string]string{
		"not json":         `{`,
		"wrong resource":   strings.Replace(doc("Patient/P-1042", "Anna Müller", letterB64), `"DocumentReference"`, `"Patient"`, 1),
		"wrong type":       strings.Replace(doc("Patient/P-1042", "Anna Müller", letterB64), "18842-5", "11488-4", 1),
		"not a patient":    doc("Group/G-1", "Anna Müller", letterB64),
		"no patient id":    doc("Patient/", "Anna Müller", letterB64),
		"no name":          doc("Patient/P-1042", " ", letterB64),
		"bad base64":       doc("Patient/P-1042", "Anna Müller", "%%%"),
		"empty letter":     doc("Patient/P-1042", "Anna Müller", base64.StdEncoding.EncodeToString([]byte("  "))),
		"not utf-8":        doc("Patient/P-1042", "Anna Müller", base64.StdEncoding.EncodeToString([]byte{0xff, 0xfe})),
		"no content":       `{"resourceType":"DocumentReference","status":"current","type":{"coding":[{"system":"http://loinc.org","code":"18842-5"}]},"subject":{"reference":"Patient/P-1","display":"A"}}`,
		"entered in error": strings.Replace(doc("Patient/P-1042", "Anna Müller", letterB64), `"current"`, `"entered-in-error"`, 1),
	}
	for name, body := range cases {
		if _, err := Parse([]byte(body)); !errors.Is(err, ErrInvalid) {
			t.Errorf("%s: expected ErrInvalid, got %v", name, err)
		}
	}
}

func TestErrorDoesNotLeakPatientData(t *testing.T) {
	_, err := Parse([]byte(doc("Patient/P-1042", "Anna Müller", "%%%")))
	if strings.Contains(err.Error(), "Anna") || strings.Contains(err.Error(), "P-1042") {
		t.Fatalf("PHI in error: %v", err)
	}
}
