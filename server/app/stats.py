"""Summary statistics in the layout of the benchmark report: avg, min, max, p99, p90, p50, std."""
import math


def Get_Percentile(sorted_values, fraction):
    """Linear interpolation between closest ranks (the same definition numpy uses by default)."""
    if not sorted_values:
        return None
    position = (len(sorted_values) - 1) * fraction
    low, high = math.floor(position), math.ceil(position)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (position - low)


def Get_Summary(values):
    """None when there is nothing to summarise. std is the sample standard deviation (n - 1); one value gives 0."""
    data = sorted(v for v in values if v is not None)
    if not data:
        return None
    mean = sum(data) / len(data)
    std = math.sqrt(sum((v - mean) ** 2 for v in data) / (len(data) - 1)) if len(data) > 1 else 0.0
    return {'count': len(data), 'avg': mean, 'min': data[0], 'max': data[-1], 'p99': Get_Percentile(data, 0.99),
            'p90': Get_Percentile(data, 0.90), 'p50': Get_Percentile(data, 0.50), 'std': std}


METRICS = ['ttft_ms', 'ttst_ms', 'itl_ms', 'latency_ms', 'prefill_tps', 'decode_tps', 'prompt_tokens', 'output_tokens']


def Get_RunStats(samples):
    """Per-metric summary over a run's measured samples (dict rows). Failed samples are excluded from the numbers."""
    good = [s for s in samples if s.get('ok', True) and s.get('phase', 'measured') == 'measured']
    return {metric: Get_Summary([s.get(metric) for s in good]) for metric in METRICS}
