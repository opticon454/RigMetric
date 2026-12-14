from psycopg.types.json import Jsonb

from tests.helpers import Add_TestRun, Add_TestTelemetry
from tests.test_api import client  # noqa: F401


async def test_run_telemetry_chart_keeps_interleaved_sensor_series(client):
    pool = client.app.state.pool
    run = await Add_TestRun(pool)
    readings = [('gpu0', 'power_w'), ('gpu0', 'temp_c'), ('gpu1', 'temp_c'), ('cpu', 'package_temp_c')]
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.executemany(
                "INSERT INTO telemetry (ts, run_id, device, metric, value) "
                "VALUES (now() + %s * interval '1 millisecond', %s, %s, %s, %s)",
                [(tick * len(readings) + index, run, device, metric, tick)
                 for tick in range(4) for index, (device, metric) in enumerate(readings)],
            )
    response = (await client.get(f'/api/runs/{run}/telemetry?max_points=8')).json()
    points = response['points']
    assert response['total'] == 16
    assert len(points) == 8
    assert [(p['device'], p['metric'], p['value']) for p in points] == [
        (device, metric, tick) for tick in (0, 3) for device, metric in readings
    ]


async def test_run_telemetry_summary_uses_all_stored_readings_and_selected_gpus(client):
    pool = client.app.state.pool
    run = await Add_TestRun(pool, settings={'gpus': {'indexes': ['1', '2']}})
    await Add_TestTelemetry(pool, run, [
        ('gpu0', 'clock_sm_mhz', 500), ('gpu0', 'throttle_reasons', 0x80),
        ('gpu1', 'clock_sm_mhz', 1600), ('gpu1', 'clock_sm_mhz', 1000),
        ('gpu1', 'clock_mem_mhz', 3000), ('gpu1', 'clock_mem_mhz', 5000), ('gpu1', 'clock_mem_mhz', 2000),
        ('gpu1', 'clock_mem_mhz', None), ('gpu1', 'temp_c', 57), ('gpu1', 'temp_c', 60),
        ('gpu1', 'power_w', 85), ('gpu1', 'power_w', 115), ('gpu1', 'fan_pct', 0), ('gpu1', 'fan_pct', 60),
        ('gpu1', 'throttle_reasons', 0x107), ('gpu1', 'throttle_reasons', 0x78), ('gpu1', 'throttle_reasons', 0x44),
        ('gpu2', 'throttle_reasons', 0), ('gpu2', 'throttle_reasons', 0x103), ('gpu2', 'throttle_reasons', 4.5),
        ('cpu', 'avg_clock_mhz', 2300), ('cpu', 'avg_clock_mhz', 2500),
        ('cpu', 'max_clock_mhz', 3300), ('cpu', 'max_clock_mhz', 3700),
        ('cpu', 'fan_rpm', 900), ('cpu', 'fan_rpm', 1100),
        ('cpu', 'package_power_w', 30), ('cpu', 'package_power_w', 40),
        ('cpu', 'package_temp_c', 60), ('cpu', 'package_temp_c', 65),
        ('fans', 'board_fan3_rpm', 950), ('fans', 'board_fan3_rpm', 800), ('fans', 'board_rear_rpm', 1300),
    ])
    detail = (await client.get(f'/api/runs/{run}')).json()
    assert detail['run']['telemetry_summary'] == {
        'gpus': {
            'gpu1': {'median_clock_sm_mhz': 1300, 'min_clock_sm_mhz': 1000, 'median_clock_mem_mhz': 3000,
                     'max_temp_c': 60, 'median_power_w': 100, 'median_fan_pct': 30, 'max_fan_pct': 60,
                     'throttle_reasons': ['Power cap', 'Hardware slowdown', 'Sync boost',
                                          'Software thermal slowdown', 'Hardware thermal slowdown']},
            'gpu2': {'throttle_reasons': []},
        },
        'cpu': {'median_avg_clock_mhz': 2400, 'median_max_clock_mhz': 3500, 'median_fan_rpm': 1000, 'max_fan_rpm': 1100,
                'median_package_power_w': 35, 'max_package_temp_c': 65},
        'fans': {'board_fan3_rpm': 950, 'board_rear_rpm': 1300},
        'throttled': True,
    }


async def test_speed_comparison_and_badge_use_only_known_slowdowns(client):
    pool = client.app.state.pool
    old = await Add_TestRun(pool, family='telemetry-old')
    slow = await Add_TestRun(pool, family='telemetry-slow', settings={'gpus': {'indexes': [1]}})
    idle = await Add_TestRun(pool, family='telemetry-idle', settings={'gpus': {'indexes': ['2']}})
    await Add_TestTelemetry(pool, old, [('gpu0', 'clock_sm_mhz', 900), ('system', 'fan_rpm', 1250)])
    await Add_TestTelemetry(pool, slow, [('gpu1', 'throttle_reasons', 0x80)])
    await Add_TestTelemetry(pool, idle, [('gpu2', 'throttle_reasons', 0x103), ('gpu1', 'throttle_reasons', 0x80)])
    async with pool.connection() as conn:
        for run in (old, slow, idle):
            await conn.execute("INSERT INTO samples (run_id, phase, seq, ok, decode_tps) VALUES (%s, 'measured', 0, true, 100), (%s, 'measured', 1, true, 100)",
                               (run, run))
    rows = (await client.get('/api/runs?q=telemetry-')).json()['runs']
    assert {row['family']: row['throttled'] for row in rows} == {'telemetry-old': False, 'telemetry-idle': False, 'telemetry-slow': True}
    comparison = (await client.get(f'/api/compare?ids={old},{slow},{idle}')).json()['runs']
    assert comparison[0]['run']['telemetry_summary'] == {
        'gpus': {'gpu0': {'median_clock_sm_mhz': 900, 'min_clock_sm_mhz': 900}},
        'cpu': {}, 'fans': {'system_fan_rpm': 1250}, 'throttled': False,
    }
    assert comparison[1]['run']['telemetry_summary']['gpus']['gpu1']['throttle_reasons'] == ['Hardware power brake']
    assert comparison[1]['versus_first']['verdict'] == comparison[2]['versus_first']['verdict'] == 'equivalent'
    assert comparison[1]['versus_first']['note'] == 'GPU throttling recorded in this run.'
    assert 'note' not in comparison[2]['versus_first']


async def test_summary_and_badge_use_gpu_mode_names_when_indexes_are_missing(client):
    pool = client.app.state.pool
    run = await Add_TestRun(pool, family='named-gpus', gpu_mode='Example A + Example B')
    hardware = {'gpus': [{'index': 0, 'name': 'NVIDIA GeForce Example A'},
                        {'index': 1, 'name': 'NVIDIA Example B'},
                        {'index': 2, 'name': 'Example C'}]}
    async with pool.connection() as conn:
        await conn.execute('UPDATE runs SET hardware = %s WHERE id = %s', (Jsonb(hardware), run))
    await Add_TestTelemetry(pool, run, [
        ('gpu0', 'clock_sm_mhz', 1600), ('gpu1', 'clock_sm_mhz', 1700), ('gpu2', 'clock_sm_mhz', 210),
        ('gpu2', 'throttle_reasons', 0x04),
    ])
    detail = (await client.get(f'/api/runs/{run}')).json()['run']['telemetry_summary']
    assert set(detail['gpus']) == {'gpu0', 'gpu1'}
    assert not detail['throttled']
    rows = (await client.get('/api/runs?family=named-gpus')).json()['runs']
    assert not rows[0]['throttled']
