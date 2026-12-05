"""Integration acceptance for snapshot ownership; run only on the dedicated compose test stack."""
import json
import os
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import replace
from multiprocessing import get_context
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from threading import Event, current_thread

from service import hybrid
from service.agent_cli import LocalAgent
from service.domain import IndexUnavailable, Source
from service.elastic import Elasticsearch
from service.repository import Postgres, SnapshotSlot
from service.search_snapshots import acquire, active_index, snapshot_key
from service.usecases import Demo


def process_submit(job, barrier):
    registry = Postgres(os.environ["DATABASE_URL"])
    index = Elasticsearch(os.environ["ELASTICSEARCH_URL"])
    demo = Demo(registry, LocalAgent(Path.cwd()), index)
    with patch.object(hybrid, "add_vectors", wraps=hybrid.add_vectors) as vectors:
        barrier.wait(timeout=45)
        result, created = demo.submit(job)
        assert created
        return result["run_id"], vectors.call_count


def verify_shared_indices(demo, standalone):
    registry, index = demo.registry, demo.index
    data = Source("добавление.txt", "Стандарт S9\n1. Объект Ствол. Масса 10 кг.".encode())
    job = replace(standalone, operation_id=uuid4(), files=(*standalone.files, data))
    second = replace(job, operation_id=uuid4(), files=tuple(reversed(job.files)))
    ctx = get_context("spawn")
    with ctx.Manager() as manager, ProcessPoolExecutor(2, mp_context=ctx) as pool:
        gate = manager.Barrier(2)
        futures = [pool.submit(process_submit, item, gate) for item in (job, second)]
        (a, a_calls), (b, b_calls) = [f.result(timeout=150) for f in futures]
    assert a != b and a_calls + b_calls == 1
    ra, rb = (registry.run(k) for k in (a, b))
    sa, sb = (r["report"]["retrieval"] for r in (ra, rb))
    assert {sa["index_reused"], sb["index_reused"]} == {True, False}
    assert ra["set_id"] != rb["set_id"] and ra["report"]["findings"] == rb["report"]["findings"]
    assert sa["snapshot_key"] == sb["snapshot_key"] and sa["index_id"] == sb["index_id"]
    assert sa["index_id"] not in (str(a), str(b))
    assert demo.search(a, "Вал") == demo.search(b, "Вал")
    preview = replace(job, operation_id=uuid4(), set_id=ra["set_id"], base_run_id=a,
                      files=(data,), replace_name=data.name)
    with patch.object(index, "write", side_effect=AssertionError("rebuilding a published snapshot")):
        demo.preview(preview)
    assert index.present(sa["index_id"])

    # A failed probe and a later successful probe are visible through both runs.
    with patch.object(index, "present", side_effect=IndexUnavailable("Elasticsearch недоступен")):
        assert demo.sync(a)["index_status"] == "pending"
    assert demo.run_with_documents(b)["index_status"] == "pending"
    assert demo.sync(b)["index_status"] == "ready"
    assert active_index(registry, sa, a) == active_index(registry, sb, b)
    assert demo.search(a, "Вал") == demo.search(b, "Вал")
    assert demo.run_with_documents(a)["index_error"] is None

    # A failed rebuild followed by a repair from the other run publishes one new generation for both.
    index.remove(sa["index_id"])
    with patch.object(index, "restore_snapshot", side_effect=IndexUnavailable("Ошибка восстановления")):
        assert demo.sync(a)["index_status"] == "pending"
    assert registry.run(b)["index_status"] == "pending"
    assert demo.sync(b)["index_status"] == "ready"
    replay, created = demo.submit(job)
    assert not created and replay["index_status"] == "ready" and replay["index_error"] is None
    assert {row["index_status"] for row in registry.sets() if row["run_id"] in (a, b)} == {"ready"}
    live = active_index(registry, sb, b)
    assert str(live) != sb["index_id"] and demo.search(a, "Вал") == demo.search(b, "Вал")
    with patch.object(index, "write", side_effect=AssertionError("unexpected rebuild")):
        assert demo.sync(b)["index_status"] == "ready"

    # Keep an unpublished preview alive while the same revision is built and published.
    changed = replace(data, data=data.data.replace(b"10", b"20"))
    revision = replace(preview, files=(changed,), operation_id=uuid4())
    open_preview, publish_done = Event(), Event()
    private = []
    invoke = demo.agent._invoke
    def overlap(args):
        if current_thread().name.startswith("private-preview"):
            config = json.loads(Path(args[args.index("--search")+1]).read_text())
            private.append(config["retrieval"]["index_id"])
            open_preview.set()
            assert publish_done.wait(120)
        return invoke(args)
    with patch.object(demo.agent, "_invoke", side_effect=overlap), ThreadPoolExecutor(1, thread_name_prefix="private-preview") as pool:
        future = pool.submit(demo.preview, revision)
        try:
            assert open_preview.wait(120)
            updated, created = demo.submit(replace(revision, operation_id=uuid4()))
            assert created
        finally:
            publish_done.set()
        future.result(timeout=100)
    info = registry.run(updated["run_id"])["report"]["retrieval"]
    assert info["snapshot_key"] != sa["snapshot_key"] and not info["index_reused"]
    assert private != [info["index_id"]] and not index.present(private[0]) and index.present(info["index_id"])
    assert demo.search(b, "Ствол") != demo.search(updated["run_id"], "Ствол")

    # An error after PostgreSQL's commit cannot make cleanup remove either a snapshot or a saved run.
    publish = registry.publish
    def lost_commit(*args):
        publish(*args)
        raise ConnectionError("lost run commit acknowledgement")
    third = replace(job, operation_id=uuid4())
    with patch.object(registry, "publish", side_effect=lost_commit):
        try:
            demo.submit(third)
        except ConnectionError:
            pass
        else:
            raise AssertionError("fault not delivered")
    replay, created = demo.submit(third)
    assert not created and demo.search(replay["run_id"], "Вал") == demo.search(a, "Вал")

    # An older row with no snapshot binding must keep its original public search and sync behaviour.
    legacy = uuid4()
    with registry.connection() as conn:
        conn.execute("""INSERT INTO runs(id,set_id,operation_id,fingerprint,analysis_date,report,materials,index_status)
                        SELECT %s,set_id,%s,'legacy',analysis_date,%s::jsonb,materials,'pending' FROM runs WHERE id=%s""",
                     (legacy, uuid4(), json.dumps({"retrieval":{"index_id": str(uuid4()), "indexed": False}}), a))
    assert demo.sync(legacy)["index_status"] == "ready" and demo.search(legacy, "Вал")
    assert index.present(legacy)


def abandon(fingerprint, generation):
    registry = Postgres(os.environ["DATABASE_URL"])
    with registry.snapshot_lock(fingerprint) as slot:
        slot.reserve(generation)
        os._exit(0)


def verify_generation_recovery(demo):
    index, registry = demo.index, demo.registry
    materials = [dict(doc_id="R", version="1", source_file="original.txt", section_id="1",
                      text="Проверка границы.", collection="upload")]
    fp = snapshot_key(materials, "test-model", None)
    others = [{**materials[0], k: "другой"} for k in materials[0]]
    assert all(snapshot_key([item], "test-model", None) != fp for item in others)
    assert snapshot_key(materials, "new-model", None) != fp and snapshot_key(materials, "test-model", ["pub","ready"]) != fp
    with patch("service.search_snapshots.INDEX_FORMAT", "new-mappings"):
        assert snapshot_key(materials, "test-model", None) != fp
    old = uuid4()
    proc = get_context("spawn").Process(target=abandon, args=(fp, old))
    proc.start()
    proc.join(timeout=30)
    assert proc.exitcode == 0
    def write(gen):
        index.write(gen, materials)
    def partial(gen):
        write(gen)
        raise IndexUnavailable("partial bulk")
    try:
        acquire(registry, index, fp, partial)
    except IndexUnavailable:
        pass
    assert registry.snapshot_generation(fp) is None
    original = SnapshotSlot.publish
    def lost_ack(slot, gen):
        original(slot, gen)
        raise ConnectionError("lost snapshot commit acknowledgement")
    with patch.object(SnapshotSlot, "publish", lost_ack):
        try:
            acquire(registry, index, fp, write)
        except ConnectionError:
            pass
    def unexpected_build(gen):
        raise AssertionError("rebuilding a committed snapshot")
    current, reused = acquire(registry, index, fp, unexpected_build)
    assert reused and current != str(old) and index.present(current)
    # A delayed operation with the old generation cannot overwrite or publish the winning index.
    write(old)
    from service.domain import Conflict
    with registry.snapshot_lock(fp) as slot:
        try:
            slot.publish(old)
        except Conflict:
            pass
        else:
            raise AssertionError("stale generation published")
    assert str(registry.snapshot_generation(fp)) == current and index.present(current)
    # A recreated physical name without its ready marker must not serve as a shared snapshot.
    index.remove(current)
    write(current)
    assert index.present(current) and not index.present(current, fp)
    replacement, reused = acquire(registry, index, fp, write)
    assert not reused and replacement != current and index.present(replacement, fp)
    index.remove(current)
    index.remove(old)
