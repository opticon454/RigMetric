import httpx
import pytest
import pytest_asyncio

from app import main
from tests.helpers import Add_TestRun, Run_App


@pytest_asyncio.fixture
async def client(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')
    app = main.Create_App()
    async with Run_App(app):
        async with app.state.pool.connection() as conn:
            # The exact filter list needs no runs left by earlier tests in the session database.
            # DELETE, not TRUNCATE: TRUNCATE takes exclusive table locks that deadlock with the app's live background loops (seen in CI).
            await conn.execute('DELETE FROM runs')
            await conn.commit()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t') as c:
            c.app = app
            yield c


async def test_model_family_filtering(client):
    pool = client.app.state.pool
    await Add_TestRun(pool, family='Qwen3.6-35B-A3B')
    await Add_TestRun(pool, family='Huihui-Qwen3.8-Flash-Next-abliterated')
    await Add_TestRun(pool, family='Gemma 4 31B')
    qwen = (await client.get('/api/runs?model_family=Qwen')).json()
    assert qwen['total'] == 2
    qwen38 = (await client.get('/api/runs?model_family=Qwen%203.8')).json()
    assert qwen38['total'] == 1
    opts = (await client.get('/api/filters')).json()
    assert set(opts['model_family']) == {'Gemma', 'Gemma 4', 'Qwen', 'Qwen 3.6', 'Qwen 3.8'}


@pytest_asyncio.fixture
async def db_pool(database_url):
    from app import db
    pool = await db.Open_Pool(database_url)
    yield pool
    await pool.close()


SQL_MODEL_TESTS = [
    ('Qwen3.6-35B-A3B', 'Qwen', 'Qwen 3.6'),
    ('Huihui-Qwen3.8-Flash-Next-abliterated', 'Qwen', 'Qwen 3.8'),
    ('Gemma 4 26B-A4B', 'Gemma', 'Gemma 4'),
    ('GLM-5.3-Flash 320B-A18B', 'GLM', 'GLM 5.3'),
    ('DeepSeek-V4.1-Flash-1017', 'DeepSeek', 'DeepSeek 4.1'),
    ('Flint 40B-A2.5B', 'Flint', 'Flint'),
    ('gpt-oss-20b', 'GPT-OSS', 'GPT-OSS'),
    ('Phi-3.5-mini 3.8B', 'Phi', 'Phi 3.5'),
    ('Ministral 3 Instruct', 'Mistral', 'Mistral 3'),
    ('LFM2.5-8B-A1B', 'LFM', 'LFM 2.5'),
    ('', None, None),
    (None, None, None),
]


@pytest.mark.parametrize('model_name,expected_family,expected_series', SQL_MODEL_TESTS)
async def test_model_family_of_function(db_pool, model_name, expected_family, expected_series):
    async with db_pool.connection() as conn:
        if model_name is None:
            row = await (await conn.execute(
                'SELECT model_family_of(NULL) AS f')).fetchone()
        else:
            row = await (await conn.execute(
                'SELECT model_family_of(%s) AS f', (model_name,))).fetchone()
        assert row['f'] == expected_family


@pytest.mark.parametrize('model_name,expected_family,expected_series', SQL_MODEL_TESTS)
async def test_model_series_of_function(db_pool, model_name, expected_family, expected_series):
    async with db_pool.connection() as conn:
        if model_name is None:
            row = await (await conn.execute(
                'SELECT model_series_of(NULL) AS s')).fetchone()
        else:
            row = await (await conn.execute(
                'SELECT model_series_of(%s) AS s', (model_name,))).fetchone()
        assert row['s'] == expected_series


async def test_generated_columns_on_insert(db_pool):
    id_ = await Add_TestRun(pool=db_pool, family='Qwen3.6-35B-A3B')
    async with db_pool.connection() as conn:
        row = await (await conn.execute(
            'SELECT model_family, model_series FROM runs WHERE id = %s', (id_,))).fetchone()
        assert row['model_family'] == 'Qwen'
        assert row['model_series'] == 'Qwen 3.6'


async def test_generated_columns_multi_models(db_pool):
    tests = [
        ('Huihui-Qwen3.8-Flash-Next-abliterated', 'Qwen', 'Qwen 3.8'),
        ('Gemma 4 26B-A4B', 'Gemma', 'Gemma 4'),
        ('GLM-5.3-Flash 320B-A18B', 'GLM', 'GLM 5.3'),
        ('DeepSeek-V4.1-Flash-1017', 'DeepSeek', 'DeepSeek 4.1'),
        ('Phi-3.5-mini 3.8B', 'Phi', 'Phi 3.5'),
        ('Ministral 3 Instruct', 'Mistral', 'Mistral 3'),
        ('LFM2.5-8B-A1B', 'LFM', 'LFM 2.5'),
    ]
    for family, exp_family, exp_series in tests:
        id_ = await Add_TestRun(pool=db_pool, family=family)
        async with db_pool.connection() as conn:
            row = await (await conn.execute(
                'SELECT model_family, model_series FROM runs WHERE id = %s', (id_,))).fetchone()
            assert row['model_family'] == exp_family
            assert row['model_series'] == exp_series


async def test_generated_columns_flint_no_series(db_pool):
    id_ = await Add_TestRun(pool=db_pool, family='Flint 40B-A2.5B')
    async with db_pool.connection() as conn:
        row = await (await conn.execute(
            'SELECT model_family, model_series FROM runs WHERE id = %s', (id_,))).fetchone()
        assert row['model_family'] == 'Flint'
        assert row['model_series'] == 'Flint'


async def test_generated_columns_gpt_oss_no_series(db_pool):
    id_ = await Add_TestRun(pool=db_pool, family='gpt-oss-20b')
    async with db_pool.connection() as conn:
        row = await (await conn.execute(
            'SELECT model_family, model_series FROM runs WHERE id = %s', (id_,))).fetchone()
        assert row['model_family'] == 'GPT-OSS'
        assert row['model_series'] == 'GPT-OSS'


async def test_generated_columns_null_family(db_pool):
    id_ = await Add_TestRun(pool=db_pool, family=None)
    async with db_pool.connection() as conn:
        row = await (await conn.execute(
            'SELECT model_family, model_series FROM runs WHERE id = %s', (id_,))).fetchone()
        assert row['model_family'] is None
        assert row['model_series'] is None


async def test_generated_columns_empty_family(db_pool):
    id_ = await Add_TestRun(pool=db_pool, family='')
    async with db_pool.connection() as conn:
        row = await (await conn.execute(
            'SELECT model_family, model_series FROM runs WHERE id = %s', (id_,))).fetchone()
        assert row['model_family'] is None
        assert row['model_series'] is None


async def test_unknown_name_fallback(db_pool):
    id_ = await Add_TestRun(pool=db_pool, family='UnknownModelXYZ-99B')
    async with db_pool.connection() as conn:
        row = await (await conn.execute(
            'SELECT model_family, model_series FROM runs WHERE id = %s', (id_,))).fetchone()
        assert row['model_family'] == 'Unknownmodelxyz'
        assert row['model_series'] == 'Unknownmodelxyz'


async def test_model_family_of_unknown_fallback(db_pool):
    async with db_pool.connection() as conn:
        row = await (await conn.execute(
            'SELECT model_family_of(%s) AS f', ('UnknownModelXYZ-99B',))).fetchone()
        assert row['f'] == 'Unknownmodelxyz'


async def test_model_series_of_unknown_fallback(db_pool):
    async with db_pool.connection() as conn:
        row = await (await conn.execute(
            'SELECT model_series_of(%s) AS s', ('UnknownModelXYZ-99B',))).fetchone()
        assert row['s'] == 'Unknownmodelxyz'


async def test_run_list_names_the_test_each_run_performed(client):
    pool = client.app.state.pool
    await Add_TestRun(pool, kind='quality', family='t-quality', settings={'set': 'gsm8k'})
    await Add_TestRun(pool, kind='load', family='t-load', settings={'mode': 'rate'})
    await Add_TestRun(pool, kind='agent', family='t-cli', settings={'harness': 'cli', 'cli': 'opencode', 'task': 'fix-bug'})
    await Add_TestRun(pool, kind='agent', family='t-tb', settings={'harness': 'harbor'})
    await Add_TestRun(pool, kind='speed', family='t-speed', settings={'prompt_tokens_target': 16000})
    await Add_TestRun(pool, kind='speed', family='t-recorded', settings={'test': 'speed.short', 'prompt_tokens_target': 256})
    tests = {r['family']: r['test'] for r in (await client.get('/api/runs?limit=50')).json()['runs']}
    assert tests == {'t-quality': 'quality.gsm8k', 't-load': 'load.rate', 't-cli': 'agent.cli opencode fix-bug', 't-tb': 'agent.terminalbench', 't-speed': 'speed, 16000 token prompt', 't-recorded': 'speed.short'}
