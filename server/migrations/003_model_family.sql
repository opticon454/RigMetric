-- The general model family (Qwen, Gemma, GLM...) and its versioned series (Qwen 3.6, Gemma 4) worked out from the model name.
-- runs.family keeps holding the model name itself.

CREATE FUNCTION model_family_of(name text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN name IS NULL OR btrim(name) = '' THEN NULL
        ELSE CASE lower(substring(regexp_replace(btrim(name), '^huihui[- ]+', '', 'i') from '^[A-Za-z]+'))
            WHEN 'qwen' THEN 'Qwen' WHEN 'qwythos' THEN 'Qwen' WHEN 'deepseek' THEN 'DeepSeek' WHEN 'gemma' THEN 'Gemma'
            WHEN 'glm' THEN 'GLM' WHEN 'nemotron' THEN 'Nemotron' WHEN 'ling' THEN 'Ling' WHEN 'lfm' THEN 'LFM'
            WHEN 'minimax' THEN 'MiniMax' WHEN 'ministral' THEN 'Mistral' WHEN 'devstral' THEN 'Mistral' WHEN 'mistral' THEN 'Mistral'
            WHEN 'phi' THEN 'Phi' WHEN 'gpt' THEN 'GPT-OSS' WHEN 'llama' THEN 'Llama' WHEN 'ornith' THEN 'Ornith'
            WHEN 'kat' THEN 'KAT' WHEN 'swift' THEN 'Swift' WHEN 'flint' THEN 'Flint'
            ELSE initcap(substring(regexp_replace(btrim(name), '^huihui[- ]+', '', 'i') from '^[A-Za-z]+'))
        END
    END
$$;

-- "Qwen 3.6" from Qwen3.6-35B-A3B; the version is the first number after the name, unless it is a parameter count (40B).
CREATE FUNCTION model_series_of(name text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT model_family_of(name) || coalesce(' ' || (regexp_match(
        regexp_replace(btrim(name), '^huihui[- ]+', '', 'i'), '^[A-Za-z]+[ -]*[Vv]?([0-9]+(?:\.[0-9]+)?)(?![0-9.]*[Bb])'))[1], '')
$$;

ALTER TABLE runs ADD COLUMN model_family text GENERATED ALWAYS AS (model_family_of(family)) STORED;
ALTER TABLE runs ADD COLUMN model_series text GENERATED ALWAYS AS (model_series_of(family)) STORED;
CREATE INDEX runs_model_family ON runs (model_family, model_series);
