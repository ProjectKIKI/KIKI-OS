package aiconsole

import (
	"bufio"
	"encoding/json"
	"errors"
	"io"
	"regexp"
	"strings"
	"unicode"
)

// Only preview a display-only message. Command plans stay buffered until validated.
var messageStart = regexp.MustCompile(`^\s*\{\s*"kind"\s*:\s*"message"\s*,\s*"schema"\s*:\s*"kiki-ai-message-v1"\s*,\s*"reply"\s*:\s*"`)

func preview(s string) string {
	loc := messageStart.FindStringIndex(s)
	if loc == nil {
		return ""
	}
	s = s[loc[1]:]
	if len(s) > 8192 {
		return ""
	}
	for i := 0; i < len(s); i++ {
		if s[i] == '\\' {
			i++
			continue
		}
		if s[i] == '"' {
			s = s[:i]
			break
		}
	}
	var v string
	if json.Unmarshal([]byte("\""+s+"\""), &v) != nil || strings.HasSuffix(v, "\uFFFD") {
		return ""
	}
	return strings.Map(func(r rune) rune {
		if unicode.IsControl(r) && r != '\n' {
			return ' '
		}
		return r
	}, v)
}

func streamPlan(body io.Reader, emit func(string)) (Plan, error) {
	scan := bufio.NewScanner(io.LimitReader(body, 4<<20))
	scan.Buffer(make([]byte, 4096), 1<<20)
	var content strings.Builder
	shown := ""
	stopped := false
	for scan.Scan() {
		line := scan.Text()
		if !strings.HasPrefix(line, "data:") {
			continue
		}
		data := strings.TrimSpace(line[5:])
		if data == "[DONE]" {
			if !stopped {
				break
			}
			plan, err := DecodePlan([]byte(content.String()))
			if err != nil {
				return Plan{}, err
			}
			if shown != "" && (plan.Schema != MessageSchema || plan.Reply != shown) {
				return Plan{}, errors.New("inconsistent streamed message")
			}
			return plan, nil
		}
		var event struct {
			Choices []struct {
				Delta  chatMessage `json:"delta"`
				Finish string      `json:"finish_reason"`
			} `json:"choices"`
			Error json.RawMessage `json:"error"`
		}
		if json.Unmarshal([]byte(data), &event) != nil || len(event.Error) > 0 || len(event.Choices) > 1 {
			return Plan{}, errors.New("invalid AI stream")
		}
		if len(event.Choices) == 0 {
			continue
		}
		part := event.Choices[0]
		if stopped || (part.Finish != "" && part.Finish != "stop") {
			return Plan{}, errors.New("incomplete AI reply")
		}
		stopped = part.Finish == "stop"
		content.WriteString(part.Delta.Content)
		if content.Len() > 128<<10 {
			return Plan{}, errors.New("AI reply too long")
		}
		if emit != nil && content.Len() < 9000 {
			text := preview(content.String())
			if len(text) > len(shown) && strings.HasPrefix(text, shown) {
				emit(text[len(shown):])
				shown = text
			}
		}
	}
	if err := scan.Err(); err != nil {
		return Plan{}, err
	}
	return Plan{}, io.ErrUnexpectedEOF
}

// Keep greetings display-only and independent of the machine inventory.
var greeting = regexp.MustCompile(`(?i)^(?:(?:한국어|영어|한글)로\s*)?(?:(?:짧게|간단히|간단하게)\s*)?(?:안녕(?:하세요)?|인사(?:해|해줘|해 줘|해 주세요|해줘요|해주세요|해 주시겠어요)|hi|hello|say hello)(?:[, ]+(?:키키야?|kiki))?[.!?]*$`)

func conversational(request string) bool {
	return greeting.MatchString(strings.TrimSpace(strings.TrimSuffix(strings.TrimSpace(request), "/no_think")))
}

// Explicitly non-executing questions must never produce an actionable plan.
var explanationOnly = regexp.MustCompile(`(?i)(?:실행하지[ ]*(?:마세요|말아|마십시오|말고|마시고|마[.!? ]|마$)|실행[ ]*없이|설명만[ ]*해|do not (?:execute|run)|without (?:running|executing) commands)`)
