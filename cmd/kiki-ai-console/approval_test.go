package main

import (
	"bytes"
	"context"
	"os"
	"strings"
	"testing"

	"example.com/aos-pkg/internal/aiconsole"
)

type approvalPlanner struct{ marker string }

func (p approvalPlanner) Plan(context.Context, string, string) (aiconsole.Plan, error) {
	return aiconsole.Plan{Schema: aiconsole.PlanSchema, Commands: []aiconsole.Command{{Argv: []string{"/usr/bin/touch", p.marker}}}}, nil
}

func TestApprovalBoundary(t *testing.T) {
	for _, tc := range []struct {
		input string
		want  bool
	}{
		{"cancel\n", false}, {"취소\n", false}, {"yes\n", false}, {"", false},
		{"execute\n", true}, {"실행\n", true},
	} {
		t.Run(strings.TrimSpace(tc.input), func(t *testing.T) {
			var buf bytes.Buffer
			dir := t.TempDir()
			c := newConsole(defaultConfig(), "", strings.NewReader(tc.input), &buf, &buf)
			c.auditLog = dir + "/audit"
			c.planner = approvalPlanner{dir + "/ran"}
			err := c.handle(context.Background(), "test")
			_, statErr := os.Stat(dir + "/ran")
			if (statErr == nil) != tc.want || (tc.want && err != nil) {
				t.Fatalf("execution mismatch %v %v %s", err, statErr, buf.String())
			}
			if tc.want || strings.Contains(buf.String(), "Cancelled.") {
				data, readErr := os.ReadFile(c.auditLog)
				if readErr != nil || strings.Contains(string(data), "executed") != tc.want ||
					strings.Contains(string(data), "approved") != tc.want ||
					strings.Contains(string(data), "cancelled") == tc.want {
					t.Fatalf("unexpected audit %v %s", readErr, data)
				}
			}
		})
	}
}
