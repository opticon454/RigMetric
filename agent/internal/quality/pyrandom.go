package quality

// A reproduction of CPython's random.Random(seed).sample(range(n), k), so the question subsets chosen here are the same ones the original
// Python harness chose for the same seed (and results stay comparable). Verified against real Python output in pyrandom_test.go.

const mtN, mtM = 624, 397

type mt19937 struct {
	mt  [mtN]uint32
	idx int
}

func (r *mt19937) initGenrand(s uint32) {
	r.mt[0] = s
	for i := 1; i < mtN; i++ {
		r.mt[i] = 1812433253*(r.mt[i-1]^(r.mt[i-1]>>30)) + uint32(i)
	}
	r.idx = mtN
}

func (r *mt19937) initByArray(key []uint32) {
	r.initGenrand(19650218)
	i, j := 1, 0
	k := mtN
	if len(key) > k {
		k = len(key)
	}
	for ; k > 0; k-- {
		r.mt[i] = (r.mt[i] ^ ((r.mt[i-1] ^ (r.mt[i-1] >> 30)) * 1664525)) + key[j] + uint32(j)
		i++
		j++
		if i >= mtN {
			r.mt[0] = r.mt[mtN-1]
			i = 1
		}
		if j >= len(key) {
			j = 0
		}
	}
	for k = mtN - 1; k > 0; k-- {
		r.mt[i] = (r.mt[i] ^ ((r.mt[i-1] ^ (r.mt[i-1] >> 30)) * 1566083941)) - uint32(i)
		i++
		if i >= mtN {
			r.mt[0] = r.mt[mtN-1]
			i = 1
		}
	}
	r.mt[0] = 0x80000000
}

func (r *mt19937) uint32() uint32 {
	if r.idx >= mtN {
		for kk := 0; kk < mtN; kk++ {
			y := (r.mt[kk] & 0x80000000) | (r.mt[(kk+1)%mtN] & 0x7fffffff)
			v := r.mt[(kk+mtM)%mtN] ^ (y >> 1)
			if y&1 != 0 {
				v ^= 0x9908b0df
			}
			r.mt[kk] = v
		}
		r.idx = 0
	}
	y := r.mt[r.idx]
	r.idx++
	y ^= y >> 11
	y ^= (y << 7) & 0x9d2c5680
	y ^= (y << 15) & 0xefc60000
	y ^= y >> 18
	return y
}

// PyRandom is random.Random(seed) for a non-negative integer seed.
type PyRandom struct{ m mt19937 }

// NewPyRandom seeds the generator the way CPython does for an int: the absolute value as 32-bit words, least significant first.
func NewPyRandom(seed uint64) *PyRandom {
	key := []uint32{uint32(seed)}
	if seed>>32 != 0 {
		key = append(key, uint32(seed>>32))
	}
	r := &PyRandom{}
	r.m.initByArray(key)
	return r
}

// GetRandBits is random.getrandbits(k) for 1 <= k <= 32.
func (r *PyRandom) GetRandBits(k int) uint32 { return r.m.uint32() >> (32 - k) }

func bitLength(n int) int {
	b := 0
	for ; n > 0; n >>= 1 {
		b++
	}
	return b
}

// RandBelow is random._randbelow(n).
func (r *PyRandom) RandBelow(n int) int {
	k := bitLength(n)
	v := int(r.GetRandBits(k))
	for v >= n {
		v = int(r.GetRandBits(k))
	}
	return v
}

// Sample is random.sample(range(n), k): k distinct indexes in selection order (callers sort them if they want).
func (r *PyRandom) Sample(n, k int) []int {
	if k > n {
		k = n
	}
	setsize := 21
	if k > 5 {
		p := 0
		for pow := 1; pow < k*3; pow *= 4 {
			p++
		}
		pow4 := 1
		for i := 0; i < p; i++ {
			pow4 *= 4
		}
		setsize += pow4
	}
	result := make([]int, k)
	if n <= setsize {
		pool := make([]int, n)
		for i := range pool {
			pool[i] = i
		}
		for i := 0; i < k; i++ {
			j := r.RandBelow(n - i)
			result[i] = pool[j]
			pool[j] = pool[n-i-1]
		}
		return result
	}
	selected := map[int]bool{}
	for i := 0; i < k; i++ {
		j := r.RandBelow(n)
		for selected[j] {
			j = r.RandBelow(n)
		}
		selected[j] = true
		result[i] = j
	}
	return result
}

// Choice is the index random.choice(seq) picks from a sequence of length n.
func (r *PyRandom) Choice(n int) int { return r.RandBelow(n) }

// RandInt is random.randint(a, b), both ends included.
func (r *PyRandom) RandInt(a, b int) int { return a + r.RandBelow(b-a+1) }
