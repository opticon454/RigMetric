-- pg_restore runs with an empty search_path, so model_series_of must not rely on it to find model_family_of (issue 137). Same signature and result.
CREATE OR REPLACE FUNCTION model_series_of(name text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT public.model_family_of(name) || coalesce(' ' || (regexp_match(
        regexp_replace(btrim(name), '^huihui[- ]+', '', 'i'), '^[A-Za-z]+[ -]*[Vv]?([0-9]+(?:\.[0-9]+)?)(?![0-9.]*[Bb])'))[1], '')
$$;
