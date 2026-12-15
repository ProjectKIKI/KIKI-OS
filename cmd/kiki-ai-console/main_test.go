package main

import (
	"bytes"
	"context"
	"net/http"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"example.com/aos-pkg/internal/aiconsole"
)

func TestRenderPlanShowsExactExecutionContext(t *testing.T) {
	plan := aiconsole.Plan{
		Schema:         aiconsole.PlanSchema,
		SummaryKO:      "설정 변경",
		Risk:           "network",
		ImpactKO:       "연결이 변경될 수 있음",
		ConfirmationKO: "명령을 확인했습니까?",
		Commands: []aiconsole.Command{{
			DescriptionKO: "설정 쓰기",
			Argv:          []string{"/bin/sh", "-c", "printf '%s' ok"},
			Directory:     "/etc",
			Environment:   map[string]string{"LANG": "ko_KR.UTF-8"},
		}},
	}
	var output bytes.Buffer
	renderPlan(&output, plan)
	for _, expected := range []string{
		"Risk: network",
		`$ /bin/sh -c 'printf '\''%s'\'' ok'`,
		"Working directory: /etc",
		"Environment: LANG=ko_KR.UTF-8",
	} {
		if !strings.Contains(output.String(), expected) {
			t.Fatalf("rendered plan missing %q:\n%s", expected, output.String())
		}
	}
}

func TestLoopbackEndpointDetection(t *testing.T) {
	for _, endpoint := range []string{
		"http://127.0.0.1:8080/v1/chat/completions",
		"http://[::1]:8080/v1/chat/completions",
		"http://localhost:8080/v1/chat/completions",
	} {
		if !isLoopbackEndpoint(endpoint) {
			t.Fatalf("%q should be detected as loopback", endpoint)
		}
	}
	if isLoopbackEndpoint("https://ai.example/v1/chat/completions") {
		t.Fatal("remote endpoint must not be detected as loopback")
	}
}

func TestColdRequestStopsBeforeInferenceOnTimeout(t *testing.T) {
	var out bytes.Buffer
	c := &console{out: &out, awaitModel: func(context.Context) error { return context.DeadlineExceeded }}
	if _, err := c.makePlan(context.Background(), "안녕하세요"); err == nil || c.awaitModel == nil {
		t.Fatal("cold request must stop before planning and retain the readiness check")
	}
}

func TestWaitForRuntimeRetriesUntilHealthy(t *testing.T) {
	var requests atomic.Int32
	client := &http.Client{Transport: roundTripFunc(func(request *http.Request) (*http.Response, error) {
		if request.URL.Path != "/health" {
			t.Fatalf("health path = %q", request.URL.Path)
		}
		status := http.StatusOK
		switch requests.Add(1) {
		case 1:
			status = http.StatusNotFound
		case 2:
			status = http.StatusServiceUnavailable
		}
		return &http.Response{StatusCode: status, Body: http.NoBody, Header: make(http.Header)}, nil
	})}

	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	if err := waitForRuntimeWithClient(ctx, "http://127.0.0.1:8080/v1/chat/completions", client, time.Millisecond); err != nil {
		t.Fatal(err)
	}
	if requests.Load() != 3 {
		t.Fatalf("requests = %d, want 3", requests.Load())
	}
}

type roundTripFunc func(*http.Request) (*http.Response, error)

func TestConsoleStartupAndHelpAreASCII(t *testing.T) {
	var output bytes.Buffer
	c := newConsole(defaultConfig(), "", strings.NewReader("/help\n/exit\n"), &output, &output)
	c.run(context.Background())
	for _, r := range output.String() {
		if r > 127 {
			t.Fatalf("non-ASCII console output: %q", output.String())
		}
	}
	if !strings.Contains(output.String(), "execute / edit / cancel") {
		t.Fatal("approval help missing")
	}
}

func (function roundTripFunc) RoundTrip(request *http.Request) (*http.Response, error) {
	return function(request)
}
