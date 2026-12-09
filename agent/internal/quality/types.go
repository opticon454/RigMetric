// Package quality asks fixed generated and pinned public benchmark questions and grades the answers.
package quality

import "rigmetric/agent/internal/engine"

// Question is one request and what a correct answer looks like.
type Question struct {
	Index     int
	System    string                   // optional system message
	Prompt    string                   // the user message
	Tools     []map[string]interface{} // tools offered with the request (OpenAI function format), for tool calling
	Reference string                   // the expected answer, as shown to a reviewer
	Meta      map[string]interface{}   // set-specific data the grader needs
}

// ToolCall is one call the engine parsed from a reply.
type ToolCall = engine.ToolCall

// Reply is what a grader reads: the answer text without a leading think block, and any tool calls.
type Reply struct {
	Text      string
	ToolCalls []ToolCall
}
