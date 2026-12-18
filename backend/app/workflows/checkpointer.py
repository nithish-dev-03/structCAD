import base64
from collections.abc import AsyncIterator, Iterator, Sequence
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from sqlalchemy import delete, select

from app.db.session import get_session_factory
from app.models.workflow import ProcessingJob, WorkflowCheckpoint


def _b64_encode_typed(serde: Any, value: Any) -> dict[str, str]:
    type_tag, raw_bytes = serde.dumps_typed(value)
    return {
        "type": str(type_tag),
        "data": base64.b64encode(raw_bytes).decode("ascii"),
    }


def _b64_decode_typed(serde: Any, payload: dict[str, str]) -> Any:
    return serde.loads_typed(
        (payload["type"], base64.b64decode(payload["data"].encode("ascii")))
    )


class DatabaseCheckpointSaver(BaseCheckpointSaver):
    """Durable SQLAlchemy/PostgreSQL-backed LangGraph checkpointer using workflow_checkpoints."""

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        raise NotImplementedError("Use async LangGraph execution (ainvoke / aget_state).")

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        raise NotImplementedError("Use async alist / aget_state.")

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        raise NotImplementedError("Use async ainvoke.")

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        raise NotImplementedError("Use async ainvoke.")

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        requested_id = get_checkpoint_id(config)

        sf = get_session_factory()
        async with sf() as db:
            rows = (
                await db.scalars(
                    select(WorkflowCheckpoint)
                    .where(
                        WorkflowCheckpoint.thread_id == thread_id,
                        WorkflowCheckpoint.node_name.in_(["__lg_checkpoint__", "__lg_write__"]),
                    )
                    .order_by(WorkflowCheckpoint.created_at.asc())
                )
            ).all()

            cp_rows = [
                r
                for r in rows
                if r.node_name == "__lg_checkpoint__"
                and (r.state_json or {}).get("checkpoint_ns", "") == checkpoint_ns
            ]
            if not cp_rows:
                return None

            target_row = None
            if requested_id:
                for r in cp_rows:
                    if (r.state_json or {}).get("checkpoint_id") == requested_id:
                        target_row = r
                        break
            else:
                cp_rows.sort(key=lambda r: str((r.state_json or {}).get("checkpoint_id", "")))
                target_row = cp_rows[-1]

            if target_row is None:
                return None

            payload = target_row.state_json or {}
            checkpoint_id = payload["checkpoint_id"]
            parent_id = payload.get("parent_checkpoint_id")
            cp_dict: Checkpoint = _b64_decode_typed(self.serde, payload["checkpoint_b64"])
            blobs_raw: dict[str, dict[str, str]] = payload.get("channel_blobs", {})
            channel_values: dict[str, Any] = {}
            for k, v in (cp_dict.get("channel_versions") or {}).items():
                bkey = f"{k}::{v}"
                if bkey in blobs_raw:
                    channel_values[k] = _b64_decode_typed(self.serde, blobs_raw[bkey])

            write_rows = [
                r
                for r in rows
                if r.node_name == "__lg_write__"
                and (r.state_json or {}).get("checkpoint_ns", "") == checkpoint_ns
                and (r.state_json or {}).get("checkpoint_id") == checkpoint_id
            ]
            write_rows.sort(key=lambda r: int((r.state_json or {}).get("idx", 0)))
            pending_writes = [
                (
                    (w.state_json or {})["task_id"],
                    (w.state_json or {})["channel"],
                    _b64_decode_typed(self.serde, (w.state_json or {})["value_b64"]),
                )
                for w in write_rows
            ]

            return CheckpointTuple(
                config={
                    "configurable": {
                        "thread_id": thread_id,
                        "checkpoint_ns": checkpoint_ns,
                        "checkpoint_id": checkpoint_id,
                    }
                },
                checkpoint={**cp_dict, "channel_values": channel_values},
                metadata=_b64_decode_typed(self.serde, payload["metadata_b64"]),
                pending_writes=pending_writes,
                parent_config=(
                    {
                        "configurable": {
                            "thread_id": thread_id,
                            "checkpoint_ns": checkpoint_ns,
                            "checkpoint_id": parent_id,
                        }
                    }
                    if parent_id
                    else None
                ),
            )

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        if config is None:
            return
        tup = await self.aget_tuple(config)
        if tup is not None:
            yield tup

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        job_id = thread_id.removeprefix("job-")
        c = checkpoint.copy()
        values: dict[str, Any] = c.pop("channel_values")  # type: ignore[misc]

        sf = get_session_factory()
        async with sf() as db:
            job = await db.get(ProcessingJob, job_id)
            if job is None:
                return {
                    "configurable": {
                        "thread_id": thread_id,
                        "checkpoint_ns": checkpoint_ns,
                        "checkpoint_id": checkpoint["id"],
                    }
                }

            # Merge channel_blobs with parent checkpoint blobs so unchanged channels remain available
            prev_blobs: dict[str, dict[str, str]] = {}
            parent_id = config["configurable"].get("checkpoint_id")
            if parent_id:
                prev_rows = (
                    await db.scalars(
                        select(WorkflowCheckpoint).where(
                            WorkflowCheckpoint.thread_id == thread_id,
                            WorkflowCheckpoint.node_name == "__lg_checkpoint__",
                        )
                    )
                ).all()
                for pr in prev_rows:
                    pjson = pr.state_json or {}
                    if pjson.get("checkpoint_id") == parent_id and pjson.get("checkpoint_ns", "") == checkpoint_ns:
                        prev_blobs = dict(pjson.get("channel_blobs", {}))
                        break

            blobs = dict(prev_blobs)
            for k, v in new_versions.items():
                if k in values:
                    blobs[f"{k}::{v}"] = _b64_encode_typed(self.serde, values[k])

            state_payload = {
                "_lg_kind": "checkpoint",
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint["id"],
                "parent_checkpoint_id": parent_id,
                "checkpoint_b64": _b64_encode_typed(self.serde, c),
                "metadata_b64": _b64_encode_typed(
                    self.serde, get_checkpoint_metadata(config, metadata)
                ),
                "channel_blobs": blobs,
            }
            db.add(
                WorkflowCheckpoint(
                    job_id=job.id,
                    project_id=job.project_id,
                    owner_id=job.owner_id,
                    thread_id=thread_id,
                    node_name="__lg_checkpoint__",
                    state_json=state_payload,
                    is_interrupted=bool(metadata.get("step", 0)),
                )
            )
            await db.commit()

        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint["id"],
            }
        }

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        checkpoint_id = config["configurable"]["checkpoint_id"]
        job_id = thread_id.removeprefix("job-")

        sf = get_session_factory()
        async with sf() as db:
            job = await db.get(ProcessingJob, job_id)
            if job is None:
                return
            for idx, (channel, val) in enumerate(writes):
                eff_idx = WRITES_IDX_MAP.get(channel, idx)
                db.add(
                    WorkflowCheckpoint(
                        job_id=job.id,
                        project_id=job.project_id,
                        owner_id=job.owner_id,
                        thread_id=thread_id,
                        node_name="__lg_write__",
                        state_json={
                            "_lg_kind": "write",
                            "checkpoint_ns": checkpoint_ns,
                            "checkpoint_id": checkpoint_id,
                            "task_id": task_id,
                            "idx": eff_idx,
                            "channel": channel,
                            "value_b64": _b64_encode_typed(self.serde, val),
                            "task_path": task_path,
                        },
                        is_interrupted=True,
                    )
                )
            await db.commit()

    async def adelete_thread(self, thread_id: str) -> None:
        sf = get_session_factory()
        async with sf() as db:
            await db.execute(
                delete(WorkflowCheckpoint).where(WorkflowCheckpoint.thread_id == thread_id)
            )
            await db.commit()
