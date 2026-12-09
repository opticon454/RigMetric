package quality

import (
	"reflect"
	"sort"
	"testing"
)

// Expected values come from CPython 3.13: random.Random(20261031).sample(range(n), k) and random.Random(12345).getrandbits(...).
func TestSampleMatchesCPython(t *testing.T) {
	const seed = 20261031
	cases := []struct {
		n, k int
		head []int
		sum  int
	}{
		{1319, 250, []int{626, 495, 769, 149, 1049, 83, 427, 506, 974, 452, 1292, 324}, 164870},
		{14042, 400, []int{5009, 3963, 12514, 12023, 6154, 1192, 8397, 669, 3419, 4048, 7796, 3623}, 2800385},
		{164, 164, []int{78, 61, 96, 18, 131, 10, 53, 63, 121, 56, 40, 27}, 13366},
		{10, 3, []int{4, 3, 6}, 13},
		{100, 60, []int{39, 30, 97, 93, 48, 9, 65, 5, 26, 31, 60, 28}, 2959},
		{2000, 30, []int{626, 495, 1564, 1502, 769, 149, 1049, 83, 427, 506, 974, 452}, 26902},
	}
	for _, c := range cases {
		got := NewPyRandom(seed).Sample(c.n, c.k)
		sum := 0
		for _, v := range got {
			sum += v
		}
		head := got
		if len(head) > len(c.head) {
			head = head[:len(c.head)]
		}
		if !reflect.DeepEqual(head, c.head) || sum != c.sum || len(got) != c.k {
			t.Errorf("sample(%d,%d): head %v sum %d, want %v sum %d", c.n, c.k, head, sum, c.head, c.sum)
		}
		sorted := append([]int(nil), got...)
		sort.Ints(sorted)
		for i := 1; i < len(sorted); i++ {
			if sorted[i] == sorted[i-1] {
				t.Fatalf("duplicate index in sample(%d,%d)", c.n, c.k)
			}
		}
	}
}

func TestGetRandBitsMatchesCPython(t *testing.T) {
	r := NewPyRandom(12345)
	want := []uint32{53, 93, 1, 104, 105}
	for i, w := range want {
		if g := r.GetRandBits(7); g != w {
			t.Errorf("getrandbits(7)[%d] = %d, want %d", i, g, w)
		}
	}
	if g := r.GetRandBits(32); g != 3448207591 {
		t.Errorf("getrandbits(32) = %d", g)
	}
	if g := r.GetRandBits(1); g != 0 {
		t.Errorf("getrandbits(1) = %d", g)
	}
	if g := r.GetRandBits(20); g != 896677 {
		t.Errorf("getrandbits(20) = %d", g)
	}
}
