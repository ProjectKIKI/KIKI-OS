package aiconsole

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestClientPlansWithOpenAICompatibleEndpoint(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
		if request.Header.Get("Authorization") != "Bearer secret" {
			t.Error("missing API authorization")
		}
		var body chatRequest
		if err := json.NewDecoder(request.Body).Decode(&body); err != nil {
			t.Fatal(err)
		}
		if len(body.Messages) != 2 || !strings.Contains(body.Messages[1].Content, "디스크 확인") {
			t.Fatalf("unexpected messages: %#v", body.Messages)
		}
		writer.Header().Set("Content-Type", "application/json")
		_, _ = writer.Write([]byte(`{"choices":[{"message":{"role":"assistant","content":"{\"schema\":\"kiki-ai-command-plan-v1\",\"summary_ko\":\"확인\",\"risk\":\"low\",\"impact_ko\":\"없음\",\"commands\":[{\"description_ko\":\"확인\",\"argv\":[\"lsblk\"]}],\"verification\":[],\"rollback\":[],\"confirmation_ko\":\"실행할까요?\"}"}}]}`))
	}))
	defer server.Close()

	client := Client{Endpoint: server.URL, Model: "test", APIKey: "secret"}
	plan, err := client.Plan(context.Background(), "디스크 확인", "inventory")
	if err != nil {
		t.Fatal(err)
	}
	if plan.Commands[0].Argv[0] != "lsblk" {
		t.Fatalf("unexpected plan: %#v", plan)
	}
}

func TestExplanationRejectsCommandPlan(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var b chatRequest
		if json.NewDecoder(r.Body).Decode(&b) != nil || !strings.Contains(b.Messages[0].Content, "Linux") || strings.Contains(b.Messages[1].Content, "private-inventory") {
			t.Error("unexpected explanation payload")
		}
		plan := Plan{Schema: PlanSchema, SummaryKO: "확인", Risk: "low", ImpactKO: "없음", ConfirmationKO: "실행?", Commands: []Command{{DescriptionKO: "확인", Argv: []string{"lsblk"}}}}
		data, _ := json.Marshal(plan)
		json.NewEncoder(w).Encode(map[string]any{"choices": []any{map[string]any{"message": chatMessage{Content: string(data)}}}})
	}))
	defer server.Close()
	c := Client{Endpoint: server.URL, Model: "test", OnReply: func(string) {}}
	if _, err := c.Plan(context.Background(), "설명만 해 주세요. 실행하지 마세요.", "private-inventory"); err == nil || !strings.Contains(err.Error(), "discarded") {
		t.Fatal(err)
	}
	if explanationOnly.MatchString("서비스를 재시작해 주세요") {
		t.Fatal("action incorrectly suppressed")
	}
}
