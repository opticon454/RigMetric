package quality

import (
	"context"
	"encoding/json"
	"fmt"
	"math"
	"sort"
	"strconv"
	"strings"
	"time"
)

// toolSpec is one invented tool: its schema and, for optional parameters, the value that leaving it out means.
type toolSpec struct {
	name, description string
	params            []toolParam
}

type toolParam struct {
	name, kind, description string // kind: string, integer, number, or enum
	values                  []string
	required                bool
	def                     interface{}
}

var (
	currencies = map[string]string{"USD": "US dollars", "EUR": "euros", "GBP": "British pounds", "JPY": "Japanese yen", "AUD": "Australian dollars",
		"CAD": "Canadian dollars", "CHF": "Swiss francs", "NZD": "New Zealand dollars", "SEK": "Swedish kronor", "INR": "Indian rupees"}
	currencyCodes = []string{"AUD", "CAD", "CHF", "EUR", "GBP", "INR", "JPY", "NZD", "SEK", "USD"}
	cities        = strings.Split("Lisbon,Oslo,Nairobi,Lima,Hanoi,Perth,Montreal,Dublin,Seoul,Tunis,Quito,Krakow,Osaka,Bergen,Auckland,Seville,Porto,Accra,Cusco,Tallinn", ",")
	restaurants   = strings.Split("Rosa's Kitchen,The Copper Pot,Blue Fern,Casa Lumo,Harbour Grill,Little Saffron,The Olive Tree,Juniper House", ",")
	cuisines      = strings.Split("italian,thai,mexican,indian,japanese,lebanese,vegan,ethiopian", ",")
	companies     = [][2]string{{"Northvale Energy", "NVLE"}, {"Brightwater Foods", "BWFD"}, {"Kestrel Robotics", "KSTR"}, {"Larchmont Bank", "LRMB"},
		{"Ostara Health", "OSTH"}, {"Pinecrest Mining", "PNCM"}, {"Quillon Software", "QLSW"}, {"Tidewell Shipping", "TDWS"}}
	eventTitles = strings.Split("Dentist,Team lunch,Piano lesson,Car service,Book club,Yoga class,Parent meeting,Haircut", ",")
	timerLabels = strings.Split("pasta,laundry,tea,bread,stretch break,parking", ",")
)

var toolCatalog = []toolSpec{
	{"get_weather", "Get the current weather in a city.", []toolParam{
		{name: "city", kind: "string", description: "City name", required: true},
		{name: "unit", kind: "enum", description: "Temperature unit", values: []string{"celsius", "fahrenheit"}, def: "celsius"}}},
	{"get_forecast", "Get the daily weather forecast for a city.", []toolParam{
		{name: "city", kind: "string", description: "City name", required: true},
		{name: "days", kind: "integer", description: "Number of days to forecast, 1 to 7", required: true}}},
	{"convert_currency", "Convert an amount of money from one currency to another.", []toolParam{
		{name: "amount", kind: "number", description: "Amount to convert", required: true},
		{name: "from_currency", kind: "enum", description: "ISO code of the currency to convert from", values: currencyCodes, required: true},
		{name: "to_currency", kind: "enum", description: "ISO code of the currency to convert to", values: currencyCodes, required: true}}},
	{"get_exchange_rate", "Get the exchange rate between two currencies, without converting an amount.", []toolParam{
		{name: "base_currency", kind: "enum", description: "ISO code of the base currency", values: currencyCodes, required: true},
		{name: "quote_currency", kind: "enum", description: "ISO code of the quote currency", values: currencyCodes, required: true}}},
	{"book_table", "Book a table at a restaurant.", []toolParam{
		{name: "restaurant", kind: "string", description: "Restaurant name", required: true},
		{name: "date", kind: "string", description: "Date as YYYY-MM-DD", required: true},
		{name: "time", kind: "string", description: "Time as HH:MM in 24-hour format", required: true},
		{name: "people", kind: "integer", description: "Number of people", required: true}}},
	{"find_restaurants", "Find restaurants in a city by cuisine.", []toolParam{
		{name: "city", kind: "string", description: "City name", required: true},
		{name: "cuisine", kind: "enum", description: "Type of food", values: cuisines, required: true}}},
	{"search_flights", "Search for flights between two cities on a date.", []toolParam{
		{name: "origin", kind: "string", description: "City to fly from", required: true},
		{name: "destination", kind: "string", description: "City to fly to", required: true},
		{name: "date", kind: "string", description: "Date as YYYY-MM-DD", required: true}}},
	{"search_trains", "Search for train journeys between two cities on a date.", []toolParam{
		{name: "origin", kind: "string", description: "City to leave from", required: true},
		{name: "destination", kind: "string", description: "City to travel to", required: true},
		{name: "date", kind: "string", description: "Date as YYYY-MM-DD", required: true}}},
	{"set_timer", "Start a countdown timer.", []toolParam{
		{name: "minutes", kind: "integer", description: "Length of the timer in minutes", required: true},
		{name: "label", kind: "string", description: "Optional name for the timer", def: ""}}},
	{"add_calendar_event", "Add an event to the user's calendar.", []toolParam{
		{name: "title", kind: "string", description: "Event title", required: true},
		{name: "date", kind: "string", description: "Date as YYYY-MM-DD", required: true},
		{name: "start_time", kind: "string", description: "Start time as HH:MM in 24-hour format", required: true},
		{name: "duration_minutes", kind: "integer", description: "Length of the event in minutes", required: true}}},
	{"get_stock_price", "Get the latest share price for a stock ticker.", []toolParam{
		{name: "symbol", kind: "string", description: "Ticker symbol in capitals", required: true}}},
	{"calculate_tip", "Work out a tip for a restaurant bill.", []toolParam{
		{name: "bill_amount", kind: "number", description: "Bill total", required: true},
		{name: "percent", kind: "number", description: "Tip percentage", required: true}}},
}

func toolByName(name string) (toolSpec, bool) {
	for _, t := range toolCatalog {
		if t.name == name {
			return t, true
		}
	}
	return toolSpec{}, false
}

func (t toolSpec) schema() map[string]interface{} {
	props, required := map[string]interface{}{}, []string{}
	for _, p := range t.params {
		prop := map[string]interface{}{"type": p.kind, "description": p.description}
		if p.kind == "enum" {
			prop["type"], prop["enum"] = "string", p.values
		}
		props[p.name] = prop
		if p.required {
			required = append(required, p.name)
		}
	}
	return map[string]interface{}{"type": "function", "function": map[string]interface{}{"name": t.name, "description": t.description,
		"parameters": map[string]interface{}{"type": "object", "properties": props, "required": required}}}
}

type call struct {
	Name string                 `json:"name"`
	Args map[string]interface{} `json:"arguments"`
}

func init() {
	register(Set{Name: "tools", Title: "Tool calling", MaxTokens: 1024, ThinkingTokens: 16384, Tools: true,
		Build: buildTools,
		Grade: func(_ context.Context, _ Grader, q Question, reply Reply) (bool, error) {
			return gradeTools(q, reply), nil
		},
		Readable: func(reply Reply) bool { return len(reply.ToolCalls) > 0 || strings.TrimSpace(reply.Text) != "" },
		SelfTest: selfTestTools})
}

func buildTools(r *PyRandom, size int) []Question {
	qs := make([]Question, size)
	for i := range qs {
		today := time.Date(2026, 1, 1, 12, 0, 0, 0, time.UTC).AddDate(0, 0, r.RandBelow(700))
		prompt, calls, offer := toolRequest(r, today)
		var names []string
		for _, c := range calls {
			names = append(names, c.Name)
		}
		names = append(names, offer...)
		for len(names) < 5 { // distractors, so choosing the tool is part of the test
			names = append(names, pick(r, toolCatalog).name)
		}
		var tools []map[string]interface{}
		seen := map[string]bool{}
		shuffle(r, names)
		for _, n := range names {
			if t, ok := toolByName(n); ok && !seen[n] {
				seen[n] = true
				tools = append(tools, t.schema())
			}
		}
		ref, _ := json.Marshal(calls)
		if len(calls) == 0 {
			ref = []byte("no tool call")
		}
		qs[i] = Question{System: fmt.Sprintf("You are a helpful assistant with access to tools. Today is %s, %d %s %d. Call a tool only when the request needs one; if no tool fits, or none is needed, reply in text without calling a tool.",
			today.Weekday(), today.Day(), today.Month(), today.Year()),
			Prompt: prompt, Tools: tools, Reference: string(ref), Meta: map[string]interface{}{"calls": calls}}
	}
	return qs
}

// toolRequest makes one request with its expected calls (none for a request no tool should answer) and any tools that must be offered.
func toolRequest(r *PyRandom, today time.Time) (string, []call, []string) {
	date := func() (string, string) {
		switch n := r.RandBelow(4); n {
		case 0:
			return "tomorrow", today.AddDate(0, 0, 1).Format("2006-01-02")
		case 1:
			return "the day after tomorrow", today.AddDate(0, 0, 2).Format("2006-01-02")
		case 2:
			d := r.RandInt(3, 20)
			return fmt.Sprintf("in %d days", d), today.AddDate(0, 0, d).Format("2006-01-02")
		default:
			t := today.AddDate(0, 0, r.RandInt(3, 60))
			return fmt.Sprintf("on %d %s %d", t.Day(), t.Month(), t.Year()), t.Format("2006-01-02")
		}
	}
	clock := func() (string, string) {
		h, m := r.RandInt(7, 21), []int{0, 15, 30, 45}[r.RandBelow(4)]
		iso := fmt.Sprintf("%02d:%02d", h, m)
		h12 := (h+11)%12 + 1
		part := map[bool]string{true: "in the morning", false: map[bool]string{true: "in the afternoon", false: "in the evening"}[h < 18]}[h < 12]
		switch {
		case h == 12 && m == 0:
			return "at noon", iso
		case m == 30 && r.RandBelow(2) == 0:
			return fmt.Sprintf("at half past %s %s", numberWords(h12), part), iso
		case m == 15 && r.RandBelow(2) == 0:
			return fmt.Sprintf("at a quarter past %s %s", numberWords(h12), part), iso
		case m == 0:
			return fmt.Sprintf("at %d %s", h12, map[bool]string{true: "am", false: "pm"}[h < 12]), iso
		}
		return fmt.Sprintf("at %d:%02d %s", h12, m, map[bool]string{true: "am", false: "pm"}[h < 12]), iso
	}
	duration := func() (string, int) {
		switch n := r.RandBelow(7); n {
		case 0:
			return "a quarter of an hour", 15
		case 1:
			return "half an hour", 30
		case 2:
			return "three quarters of an hour", 45
		case 3:
			return "an hour and a half", 90
		case 4:
			return "two hours", 120
		default:
			m := r.RandInt(2, 50) * 5
			return fmt.Sprintf("%d minutes", m), m
		}
	}
	count := func(n int) string {
		if r.RandBelow(2) == 0 {
			return numberWords(n)
		}
		return strconv.Itoa(n)
	}
	switch r.RandBelow(14) { // two in fourteen requests need no tool at all
	case 0:
		city := pick(r, cities)
		if r.RandBelow(2) == 0 {
			return fmt.Sprintf("What's the weather like in %s right now, in Fahrenheit?", city), []call{{"get_weather", map[string]interface{}{"city": city, "unit": "fahrenheit"}}}, nil
		}
		return fmt.Sprintf("What's the weather like in %s at the moment?", city), []call{{"get_weather", map[string]interface{}{"city": city}}}, []string{"get_forecast"}
	case 1:
		city, days := pick(r, cities), r.RandInt(2, 7)
		return fmt.Sprintf("Can I get the %s-day forecast for %s?", numberWords(days), city), []call{{"get_forecast", map[string]interface{}{"city": city, "days": days}}}, []string{"get_weather"}
	case 2:
		pair := sample(r, currencyCodes, 2)
		amount := r.RandInt(2, 99) * 10
		return fmt.Sprintf("How much is %s %s in %s?", count(amount), currencies[pair[0]], currencies[pair[1]]),
			[]call{{"convert_currency", map[string]interface{}{"amount": amount, "from_currency": pair[0], "to_currency": pair[1]}}}, []string{"get_exchange_rate"}
	case 3:
		pair := sample(r, currencyCodes, 2)
		return fmt.Sprintf("What's the exchange rate from %s to %s today? I don't need to convert anything.", currencies[pair[0]], currencies[pair[1]]),
			[]call{{"get_exchange_rate", map[string]interface{}{"base_currency": pair[0], "quote_currency": pair[1]}}}, []string{"convert_currency"}
	case 4:
		place, people := pick(r, restaurants), r.RandInt(2, 12)
		when, iso := date()
		at, hm := clock()
		return fmt.Sprintf("Please book a table for %s at %s %s %s.", count(people), place, when, at),
			[]call{{"book_table", map[string]interface{}{"restaurant": place, "date": iso, "time": hm, "people": people}}}, []string{"find_restaurants"}
	case 5:
		city, food := pick(r, cities), pick(r, cuisines)
		shown := food
		if food != "vegan" {
			shown = capitalise(food)
		}
		return fmt.Sprintf("Are there any good %s restaurants in %s?", shown, city), []call{{"find_restaurants", map[string]interface{}{"city": city, "cuisine": food}}}, []string{"book_table"}
	case 6:
		pair := sample(r, cities, 2)
		when, iso := date()
		tool, how := "search_trains", "a train"
		if r.RandBelow(2) == 0 {
			tool, how = "search_flights", "a flight"
		}
		return fmt.Sprintf("Find me %s from %s to %s %s.", how, pair[0], pair[1], when),
			[]call{{tool, map[string]interface{}{"origin": pair[0], "destination": pair[1], "date": iso}}}, []string{"search_trains", "search_flights"}
	case 7:
		text, minutes := duration()
		if r.RandBelow(2) == 0 {
			label := pick(r, timerLabels)
			return fmt.Sprintf("Set a timer for %s and call it %s.", text, label), []call{{"set_timer", map[string]interface{}{"minutes": minutes, "label": label}}}, nil
		}
		return fmt.Sprintf("Set a timer for %s.", text), []call{{"set_timer", map[string]interface{}{"minutes": minutes}}}, nil
	case 8:
		title := pick(r, eventTitles)
		when, iso := date()
		at, hm := clock()
		text, minutes := duration()
		return fmt.Sprintf("Put \"%s\" in my calendar %s %s, for %s.", title, when, at, text),
			[]call{{"add_calendar_event", map[string]interface{}{"title": title, "date": iso, "start_time": hm, "duration_minutes": minutes}}}, nil
	case 9:
		c := pick(r, companies)
		return fmt.Sprintf("What are shares in %s (ticker %s) trading at?", c[0], c[1]), []call{{"get_stock_price", map[string]interface{}{"symbol": c[1]}}}, nil
	case 10:
		bill, pct := r.RandInt(20, 240), []int{10, 12, 15, 18, 20}[r.RandBelow(5)]
		return fmt.Sprintf("Our bill came to $%d. What would a %d%% tip be?", bill, pct), []call{{"calculate_tip", map[string]interface{}{"bill_amount": bill, "percent": pct}}}, nil
	case 11:
		if r.RandBelow(2) == 0 {
			pair := sample(r, cities, 2)
			return fmt.Sprintf("What's the weather in %s and in %s right now?", pair[0], pair[1]),
				[]call{{"get_weather", map[string]interface{}{"city": pair[0]}}, {"get_weather", map[string]interface{}{"city": pair[1]}}}, nil
		}
		pair := sample(r, companies, 2)
		return fmt.Sprintf("Check the share prices of %s (%s) and %s (%s).", pair[0][0], pair[0][1], pair[1][0], pair[1][1]),
			[]call{{"get_stock_price", map[string]interface{}{"symbol": pair[0][1]}}, {"get_stock_price", map[string]interface{}{"symbol": pair[1][1]}}}, nil
	}
	return pick(r, []string{"Thanks, that's everything I needed for today!", "Can you explain what a haiku is?", "Translate \"good morning\" into Italian.",
		"What's a good name for a grey cat?", "Write me a two-line poem about rain.", "How many legs does a spider have?"}), nil, nil
}

// numberWords spells out 0 to 999 the British way ("two hundred and fifty").
func numberWords(n int) string {
	small := strings.Fields("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen")
	tens := strings.Fields("_ _ twenty thirty forty fifty sixty seventy eighty ninety")
	switch {
	case n < 20:
		return small[n]
	case n < 100:
		if n%10 == 0 {
			return tens[n/10]
		}
		return tens[n/10] + "-" + small[n%10]
	case n%100 == 0:
		return small[n/100] + " hundred"
	}
	return small[n/100] + " hundred and " + numberWords(n%100)
}

func expectedCalls(q Question) []call {
	calls, _ := q.Meta["calls"].([]call)
	return calls
}

// gradeTools is an exact match of the calls, in any order: the same tools, every argument equal, nothing extra.
func gradeTools(q Question, reply Reply) bool {
	want := expectedCalls(q)
	if len(want) == 0 {
		return len(reply.ToolCalls) == 0 && strings.TrimSpace(reply.Text) != ""
	}
	if len(reply.ToolCalls) != len(want) {
		return false
	}
	used := make([]bool, len(reply.ToolCalls))
	for _, w := range want {
		found := false
		for i, got := range reply.ToolCalls {
			if !used[i] && got.Name == w.Name && argsMatch(w, got.Arguments) {
				used[i], found = true, true
				break
			}
		}
		if !found {
			return false
		}
	}
	return true
}

func argsMatch(w call, raw string) bool {
	spec, ok := toolByName(w.Name)
	if !ok {
		return false
	}
	var got map[string]interface{}
	if json.Unmarshal([]byte(raw), &got) != nil {
		return false
	}
	known := map[string]toolParam{}
	for _, p := range spec.params {
		known[p.name] = p
	}
	for k := range got {
		if _, ok := known[k]; !ok {
			return false // an argument the tool does not have
		}
	}
	for _, p := range spec.params {
		want, wanted := w.Args[p.name]
		have, given := got[p.name]
		switch {
		case wanted && !given:
			return false
		case wanted && !sameValue(p, want, have):
			return false
		case !wanted && given && !(p.def != nil && sameValue(p, p.def, have)):
			return false // an optional argument nobody asked for, unless it is the default
		}
	}
	return true
}

func sameValue(p toolParam, want, have interface{}) bool {
	switch p.kind {
	case "integer", "number":
		a, ok1 := toFloat(want)
		b, ok2 := toFloat(have)
		return ok1 && ok2 && math.Abs(a-b) < 1e-9
	}
	a, ok1 := want.(string)
	b, ok2 := have.(string)
	return ok1 && ok2 && plainText(a) == plainText(b)
}

var curly = strings.NewReplacer("\u2019", "'", "\u2018", "'", "\u201c", "\"", "\u201d", "\"")

// plainText compares names the way a person would: case, spacing and curly quotes do not matter.
func plainText(s string) string {
	return strings.Join(strings.Fields(strings.ToLower(curly.Replace(s))), " ")
}

func toFloat(v interface{}) (float64, bool) {
	switch x := v.(type) {
	case float64:
		return x, true
	case int:
		return float64(x), true
	case string: // some engines send numbers as text; the value still has to be exact
		f, err := strconv.ParseFloat(strings.TrimSpace(x), 64)
		return f, err == nil
	}
	return 0, false
}

func referenceToolCalls(calls []call) []ToolCall {
	var out []ToolCall
	for _, c := range calls {
		b, _ := json.Marshal(c.Args)
		out = append(out, ToolCall{Name: c.Name, Arguments: string(b)})
	}
	return out
}

func selfTestTools(_ context.Context, _ Grader, qs []Question) error {
	for _, q := range qs {
		want := expectedCalls(q)
		offered := map[string]bool{}
		for _, t := range q.Tools {
			offered[t["function"].(map[string]interface{})["name"].(string)] = true
		}
		for _, c := range want {
			if !offered[c.Name] {
				return fmt.Errorf("tools question %d: the expected tool %s is not offered", q.Index, c.Name)
			}
		}
		if len(want) == 0 {
			if !gradeTools(q, Reply{Text: "Here you go."}) || gradeTools(q, Reply{ToolCalls: []ToolCall{{Name: "get_weather", Arguments: `{"city":"Oslo"}`}}}) {
				return fmt.Errorf("tools question %d: a text reply must pass and a call must fail", q.Index)
			}
			continue
		}
		ref := referenceToolCalls(want)
		if !gradeTools(q, Reply{ToolCalls: ref}) {
			return fmt.Errorf("tools question %d: the reference calls do not pass", q.Index)
		}
		if gradeTools(q, Reply{Text: "I would call " + want[0].Name}) {
			return fmt.Errorf("tools question %d: a reply without a call passes", q.Index)
		}
		keys := make([]string, 0, len(want[0].Args))
		for k := range want[0].Args {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		wrong := map[string]interface{}{}
		for k, v := range want[0].Args {
			wrong[k] = v
		}
		if s, ok := wrong[keys[0]].(string); ok {
			wrong[keys[0]] = s + " x"
		} else {
			f, _ := toFloat(wrong[keys[0]])
			wrong[keys[0]] = f + 1
		}
		bad := append([]ToolCall(nil), ref...)
		b, _ := json.Marshal(wrong)
		bad[0] = ToolCall{Name: want[0].Name, Arguments: string(b)}
		if gradeTools(q, Reply{ToolCalls: bad}) {
			return fmt.Errorf("tools question %d: a call with a wrong %s passes", q.Index, keys[0])
		}
	}
	return nil
}
