"""Delete the workspace and everything the app kept of it (design 12.4): the list of exactly what goes, and the deletion
for the list the person saw. Only on the computer the app runs on; it is never a hosted install's action. Once the
workspace is deleted the app has nothing to run on and stops."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, BackgroundTasks, HTTPException

from api.schemas import EraseDone, EraseFailedView, EraseIn, EraseItemView, ErasePlanView
from api.scoped import read_scoped
from engine import erase
from engine.config import Config
from engine.launcher import InstanceLock
from engine.route_words import refusal_words, said
from engine.storage import Store
from engine.storage.lease import LeaseLost
from engine.worker import Worker
from engine.workspace import Workspace


def _view(item: erase.Item) -> EraseItemView:
    return EraseItemView(
        kind=item.kind,
        path=item.path,
        name=item.name,
        files=item.files,
        bytes=item.bytes,
        commits=item.commits,
        elsewhere=item.elsewhere,
    )


def build_erase_router(
    ws: Workspace,
    cfg: Config,
    store: Store,
    worker: Worker,
    on_erased: Callable[[list[str]], None] | None = None,
    close: Callable[[], None] | None = None,
) -> APIRouter:
    """`close` gives back every file the app holds open in the workspace (its database, its log); `on_erased` stops the
    app, given the paths that were to go so they are looked over once more when it has stopped."""
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    def local_only() -> None:
        if cfg.server.mode != "local":
            raise HTTPException(status_code=403, detail=said("routes.a_workspace_is_deleted_on_the_computer"))

    @r.get("/erase")
    def erase_plan() -> ErasePlanView:
        """What deleting the workspace would remove, each with its files and size, and what stays."""
        local_only()
        found = erase.plan(ws, cfg)
        return ErasePlanView(
            name=found.name,
            items=[_view(i) for i in found.items],
            stays=[_view(i) for i in found.stays],
            token=found.token,
        )

    @r.post("/erase")
    def erase_all(body: EraseIn, background: BackgroundTasks) -> EraseDone:
        """Delete what the list with this token shows. The background work ends and the app lets go of its database and
        its log first, and it stops once the answer is sent. While something is still being finished nothing is
        deleted: what still runs would write files back, and some systems don't delete a file that is open."""
        local_only()
        lease = getattr(store, "lease", None)
        if lease is not None and not lease.heartbeat():
            raise LeaseLost  # another copy works on it now

        def let_go() -> None:
            if not worker.finish():
                worker.go_on()
                raise erase.EraseRefused(said("routes.still_working_nothing_deleted"))
            (close or store.close)()

        try:
            result = erase.erase(ws, cfg, body.token, before=let_go, held=InstanceLock(ws.private_dir).path)
        except erase.EraseRefused as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        if on_erased is not None:
            background.add_task(on_erased, [*result.removed, *(path for path, _ in result.failed)])
        return EraseDone(removed=len(result.removed), failed=[EraseFailedView(path=p, why=w) for p, w in result.failed])

    return r
