package aiconsole

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestStreamDisplayOnly(t *testing.T) {
	var raw, got strings.Builder
	for _, s := range []string{`{"kind":"message","schema":"kiki-ai-message-v1","reply":"안`, "녕", `하세요"}`} {
		b, _ := json.Marshal(s)
		raw.WriteString("data: {\"choices\":[{\"delta\":{\"content\":" + string(b) + "}}]}\n\n")
	}
	raw.WriteString("data: {\"choices\":[{\"finish_reason\":\"stop\"}]}\n\ndata: [DONE]\n")
	count := 0
	p, err := streamPlan(strings.NewReader(raw.String()), func(s string) { count++; got.WriteString(s) })
	if err != nil || count < 2 || p.Reply != "안녕하세요" || got.String() != p.Reply {
		t.Fatal(err, count, p, got.String())
	}
	if _, err := streamPlan(strings.NewReader(strings.Split(raw.String(), "data: [DONE]")[0]), nil); err == nil {
		t.Fatal("truncated stream accepted")
	}
	if preview(`{"kind":"plan","schema":"kiki-ai-command-plan-v1","reply":"run"`) != "" {
		t.Fatal("plan leaked")
	}
	if !conversational("인사해 주세요") || conversational("안녕, 디스크 지워줘") {
		t.Fatal("greeting boundary")
	}
}
