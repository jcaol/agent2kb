"""The bundled sample KB: well-formed, consistent with compile, copied only into an empty KB."""

import re

import boto3
import pytest
from moto import mock_aws

from agent2kb import sample
from agent2kb.models import Frontmatter, SourceKind
from agent2kb.s3_client import S3Client, wiki_key_for_raw
from agent2kb.utils import content_hash
from tests.test_bootstrap import BUCKET, prov_env, run_provision, s3  # noqa: F401

LINK = re.compile(r"\[\[([^\]|#]+)")


def titles(files):
    pages = [t for k, t in files.items() if k.startswith("wiki/")]
    return {Frontmatter.from_yaml_block(t)[0].title for t in pages}


def test_every_compiled_page_matches_its_source():
    files = sample.sample_files()
    raws = [k for k in files if k.startswith("raw/")]
    assert len(raws) == 3
    for raw in raws:
        page = wiki_key_for_raw("", raw)
        fm, body = Frontmatter.from_yaml_block(files[page])
        # what compile's _select_pending compares: equal means "up to date, skip"
        assert fm.raw_content_hash == content_hash(files[raw])
        assert fm.compiled and fm.source_kind == SourceKind.ARTICLE
        assert body.startswith("# ")
        raw_fm, _ = Frontmatter.from_yaml_block(files[raw])
        assert raw_fm.source_kind == SourceKind.RAW and raw_fm.title == fm.title


def test_every_link_resolves_to_a_page():
    files = sample.sample_files()
    known = titles(files)
    for key, text in files.items():
        for target in LINK.findall(text):
            assert target.strip() in known, f"{key}: [[{target}]] has no page"


def test_has_concepts_and_a_saved_answer():
    files = sample.sample_files()
    assert sum(k.startswith("wiki/concepts/") for k in files) == 2
    (out,) = [k for k in files if k.startswith("outputs/")]
    assert Frontmatter.from_yaml_block(files[out])[0].source_kind == SourceKind.QUERY_OUTPUT
    assert "README.md" not in " ".join(files)


@pytest.fixture
def kb():
    from agent2kb.models import ProfileConfig

    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="sample-test")
        profile = ProfileConfig(
            name="demo", bucket="sample-test", prefix="kbs/demo/", region="us-east-1"
        )
        yield S3Client(profile)


def test_seed_writes_into_an_empty_kb_once(kb):
    kb.upload("kbs/demo/wiki/index.md", "# index")  # scaffold of `a2kb new` does not count
    written = sample.seed(kb).written
    assert len(written) == len(sample.sample_files())
    assert "kbs/demo/wiki/concepts/release-cadence.md" in kb.list_keys(sub_prefix="wiki/")
    with pytest.raises(sample.SampleError, match="only into an empty KB"):
        sample.seed(kb)


class Outage(Exception):
    pass


def _failing_after(monkeypatch, count):
    """Every S3Client: ``count`` more uploads of sample pages work, then S3 is gone."""
    real, left = S3Client.upload, [count]

    def upload(self, key, *args, **kwargs):
        if key[len(self.prefix):] in sample.sample_files():
            if not left[0]:
                raise Outage
            left[0] -= 1
        return real(self, key, *args, **kwargs)

    monkeypatch.setattr(S3Client, "upload", upload)


@pytest.mark.parametrize("count", [0, 1, 5])
def test_seed_finishes_an_interrupted_copy(kb, monkeypatch, count):
    with monkeypatch.context() as m:
        _failing_after(m, count)
        with pytest.raises(Outage):
            sample.seed(kb)
    files = sample.sample_files()
    first = list(files)[0]
    if count:
        kb.upload(f"kbs/demo/{first}", "edited since")
    written = sample.seed(kb).written
    assert written == list(files)[count:]
    assert {k[len("kbs/demo/"):] for k in kb.list_keys(suffix=".md")} == set(files)
    if count:
        assert kb.download(f"kbs/demo/{first}") == "edited since"  # never overwritten


def test_seed_refuses_a_partial_sample_with_a_foreign_page(kb):
    files = sample.sample_files()
    first = list(files)[0]
    kb.upload(f"kbs/demo/{first}", files[first])
    kb.upload("kbs/demo/wiki/mine.md", "my note")
    with pytest.raises(sample.SampleError, match="only into an empty KB"):
        sample.seed(kb)
    assert len(kb.list_keys(suffix=".md")) == 2


def test_seed_refuses_a_kb_with_sources(kb):
    kb.upload("kbs/demo/raw/mine.md", "my note")
    with pytest.raises(sample.SampleError):
        sample.seed(kb)
    assert kb.list_keys(sub_prefix="wiki/") == []


class TestDockerSample:
    def test_provision_fills_the_new_sample_kb_and_cron_skips_it(self, tmp_path, s3):  # noqa: F811
        from agent2kb import bootstrap

        env = prov_env(tmp_path, KB_SAMPLE="sample")
        assert bootstrap.kb_names(env) == ["research", "sample"]
        result = run_provision(env, tmp_path)
        assert result.created == ["research", "sample"]
        assert len(result.sampled) == len(sample.sample_files())
        keys = {o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET)["Contents"]}
        assert "kbs/sample/wiki/concepts/full-text-search.md" in keys
        assert not any(k.startswith("kbs/research/raw/2026") for k in keys)  # only the sample KB
        # a second `up` does not copy again
        assert run_provision(env, tmp_path).sampled == []
        out = tmp_path / "crontab"
        scheduled = bootstrap.run_crontab(env, tmp_path / "home" / ".kb" / "config.yaml", out)
        assert scheduled == ["research"]
        text = out.read_text()
        assert "/data/sample sample" not in text and "the sample KB" in text

    def _pages(self, s3):  # noqa: F811
        listed = s3.list_objects_v2(Bucket=BUCKET, Prefix="kbs/sample/").get("Contents", [])
        rel = {o["Key"][len("kbs/sample/"):] for o in listed}
        return rel & set(sample.sample_files())

    @pytest.mark.parametrize("count", [0, 4])
    def test_the_next_up_finishes_an_interrupted_sample(self, tmp_path, s3, monkeypatch, count):  # noqa: F811
        env = prov_env(tmp_path, KB_SAMPLE="sample")
        with monkeypatch.context() as m:
            _failing_after(m, count)
            with pytest.raises(Outage):
                run_provision(env, tmp_path)
        assert len(self._pages(s3)) == count
        result = run_provision(env, tmp_path)
        assert result.created == [] and len(result.sampled) == len(sample.sample_files()) - count
        assert self._pages(s3) == set(sample.sample_files())
        assert run_provision(env, tmp_path).sampled == []

    def test_a_failure_before_the_copy_does_not_lose_the_sample(self, tmp_path, s3, monkeypatch):  # noqa: F811
        from agent2kb import bootstrap

        env = prov_env(tmp_path, KB_SAMPLE="sample")
        with monkeypatch.context() as m:
            m.setattr(bootstrap, "_verify_writers", lambda *a: (_ for _ in ()).throw(Outage))
            with pytest.raises(Outage):
                run_provision(env, tmp_path)
        assert len(run_provision(env, tmp_path).sampled) == len(sample.sample_files())

    def test_an_interrupted_sample_kb_with_your_own_page_is_left_alone(
        self, tmp_path, s3, monkeypatch  # noqa: F811
    ):
        env = prov_env(tmp_path, KB_SAMPLE="sample")
        with monkeypatch.context() as m:
            _failing_after(m, 4)
            with pytest.raises(Outage):
                run_provision(env, tmp_path)
        s3.put_object(Bucket=BUCKET, Key="kbs/sample/raw/mine.md", Body=b"my note")
        assert run_provision(env, tmp_path).sampled == []
        assert len(self._pages(s3)) == 4

    def test_deleted_sample_pages_do_not_come_back(self, tmp_path, s3):  # noqa: F811
        env = prov_env(tmp_path, KB_SAMPLE="sample")
        run_provision(env, tmp_path)
        page = "wiki/concepts/full-text-search.md"
        s3.delete_object(Bucket=BUCKET, Key=f"kbs/sample/{page}")
        assert run_provision(env, tmp_path).sampled == []
        assert page not in self._pages(s3)

    def test_an_existing_kb_named_as_the_sample_is_not_filled(self, tmp_path, s3):  # noqa: F811
        run_provision(prov_env(tmp_path), tmp_path)
        env = prov_env(tmp_path, KB_SAMPLE="research")
        assert run_provision(env, tmp_path).sampled == []

    def test_bad_sample_name(self, tmp_path):
        from agent2kb import bootstrap

        with pytest.raises(bootstrap.BootstrapError, match="KB_SAMPLE"):
            bootstrap.kb_names({"KB_SAMPLE": "a b"})
        with pytest.raises(bootstrap.BootstrapError, match="KB_SAMPLE"):
            bootstrap.kb_names({"KB_SAMPLE": "Bad_Name"})


def test_compile_sees_the_sample_as_up_to_date(kb):
    """The compiler's own check: no sample source is pending, so compile calls no LLM."""
    from agent2kb.compile.compiler import Compiler

    sample.seed(kb)
    raws = kb.list_keys(sub_prefix="raw/", suffix=".md")
    assert len(raws) == 3
    assert Compiler(kb.profile, kb)._select_pending(raws) == []
    # and the check is real: a changed source becomes pending
    kb.upload(raws[0], "---\ntitle: changed\n---\nnew text\n")
    assert Compiler(kb.profile, kb)._select_pending(raws) == [raws[0]]
