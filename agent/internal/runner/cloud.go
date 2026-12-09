package runner

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"fmt"
	"strconv"
	"strings"
	"sync"

	"rigmetric/agent/internal/config"
	"rigmetric/agent/internal/engine"
)

type cloudBudget struct {
	mu       sync.Mutex
	spent    float64
	reserved map[string]float64
}

func cloudCost(e config.Engine, inputs, outputs, cached int) (float64, bool) {
	price := func(key string) (float64, bool) {
		p := e.Prices[key]
		if p == nil {
			return 0, false
		}
		v, err := strconv.ParseFloat(*p, 64)
		return v, err == nil && v > 0
	}
	in, ok := price("input_price")
	out, okOut := price("output_price")
	if !ok || !okOut {
		return 0, false
	}
	cachedPrice := in
	if e.Prices["cached_input_price"] != nil {
		var valid bool
		cachedPrice, valid = price("cached_input_price")
		if cached > 0 && !valid {
			return 0, false
		}
	}
	return (float64(inputs-cached)*in + float64(outputs)*out + float64(cached)*cachedPrice) / 1000000, true
}

func requestLimits(body map[string]interface{}) (int, int, error) {
	raw, err := json.Marshal(body)
	if err != nil {
		return 0, 0, err
	}
	value := body["max_tokens"]
	if value == nil {
		value = body["max_output_tokens"]
	}
	output := 0
	switch v := value.(type) {
	case int:
		output = v
	case float64:
		if v == float64(int(v)) {
			output = int(v)
		}
	}
	if output < 1 || output > 1000000 || len(raw) > 4<<20 {
		return 0, 0, fmt.Errorf("cloud requests need a positive token limit up to one million and a body up to 4 MiB")
	}
	// Bytes plus generous framing overhead bound token use without assuming a vendor tokenizer.
	return len(raw)*2 + 256, output, nil
}

func (b *cloudBudget) reserve(id string, e config.Engine, inputs, outputs int) error {
	b.mu.Lock()
	defer b.mu.Unlock()
	estimate, known := cloudCost(e, inputs, outputs, 0)
	if p := e.Prices["cached_input_price"]; p != nil {
		if cached, err := strconv.ParseFloat(*p, 64); err == nil {
			if input := e.Prices["input_price"]; input != nil {
				if in, err := strconv.ParseFloat(*input, 64); err == nil && cached > in {
					estimate += float64(inputs) * (cached - in) / 1000000
				}
			}
		}
	}
	if e.BudgetEnabled {
		if !known || (e.JobCapUSD == nil && e.MonthlyCapUSD == nil) {
			return fmt.Errorf("%w: budgets require known prices and at least one cap", engine.ErrBudget)
		}
		if e.MonthlyCapUSD != nil && e.MonthlyRemainingUSD == nil {
			return fmt.Errorf("%w: no monthly allowance was supplied", engine.ErrBudget)
		}
		if e.MonthlyRemainingUSD != nil {
			remaining, err := strconv.ParseFloat(*e.MonthlyRemainingUSD, 64)
			total := b.spent + estimate
			for _, v := range b.reserved {
				total += v
			}
			if err != nil || total > remaining+1e-12 {
				return fmt.Errorf("%w: the next request would exceed the monthly allowance", engine.ErrBudget)
			}
		}
		if e.JobCapUSD != nil {
			cap, err := strconv.ParseFloat(*e.JobCapUSD, 64)
			if err != nil || cap <= 0 {
				return fmt.Errorf("%w: invalid job cap", engine.ErrBudget)
			}
			total := b.spent + estimate
			for _, v := range b.reserved {
				total += v
			}
			if total > cap+1e-12 {
				return fmt.Errorf("%w: the next request would exceed the job cap", engine.ErrBudget)
			}
		}
	}
	b.reserved[id] = estimate
	return nil
}

func (b *cloudBudget) settle(id string, e config.Engine, usage engine.Usage) {
	b.mu.Lock()
	defer b.mu.Unlock()
	if usage.Known {
		delete(b.reserved, id)
		if cost, ok := cloudCost(e, usage.Input, usage.Output, usage.Cached); ok {
			b.spent += cost
		}
	}
}

func (r *Runner) meter(c *engine.Client, e config.Engine) {
	jobID, stepIndex := r.jobID, r.stepIndex
	r.budgetMu.Lock()
	if r.budgetJobID != jobID {
		r.budgetJobID = jobID
		r.budgets = map[string]*cloudBudget{}
	}
	budget := r.budgets[e.ProviderID]
	if budget == nil {
		budget = &cloudBudget{reserved: map[string]float64{}}
		r.budgets[e.ProviderID] = budget
	}
	r.budgetMu.Unlock()
	c.Before = func(ctx context.Context, body map[string]interface{}) (string, error) {
		inputs, outputs, err := requestLimits(body)
		if err != nil {
			return "", err
		}
		bytes := make([]byte, 16)
		if _, err = rand.Read(bytes); err != nil {
			return "", err
		}
		id := fmt.Sprintf("%x-%x-%x-%x-%x", bytes[0:4], bytes[4:6], bytes[6:8], bytes[8:10], bytes[10:16])
		if err := budget.reserve(id, e, inputs, outputs); err != nil {
			return "", err
		}
		up, ok := r.Up.(interface {
			Authorise(context.Context, Message) error
		})
		if !ok {
			budget.settle(id, e, engine.Usage{Known: true})
			return "", fmt.Errorf("cloud requests require server authorisation support")
		}
		if err := up.Authorise(ctx, Message{"type": "cloud.request", "request_id": id, "run_id": r.RunID(), "job_id": jobID, "step_index": stepIndex, "input_limit": inputs, "output_limit": outputs}); err != nil {
			if strings.Contains(err.Error(), "budget") {
				err = fmt.Errorf("%w: %v", engine.ErrBudget, err)
			}
			return id, err
		}
		return id, nil
	}
	c.After = func(ctx context.Context, id string, usage engine.Usage) {
		budget.settle(id, e, usage)
		r.Up.Reliable(ctx, Message{"type": "cloud.usage", "request_id": id, "job_id": jobID, "step_index": stepIndex, "usage": usage})
	}
}
