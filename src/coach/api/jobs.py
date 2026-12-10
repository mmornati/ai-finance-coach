"""Background jobs of the web app: sync now, and the bank authorisation (connect / reconnect).

Both run in their own thread with their own database connection and use the existing ingest functions unchanged
(daily limits included). Nothing here ever returns a token, a key or the Enable Banking credentials: results carry
statuses and counts; the authorisation URL is the bank's own login page the user must open.
"""
from __future__ import annotations

import datetime as dt
import threading
from typing import Callable, Optional

from coach.classify.normalize import normalize_all
from coach.ingest import auth, consent as consent_mod
from coach.ingest.client import EnableBankingClient
from coach.i18n_msg import server_msg
from coach.ingest.sync import sync_all


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


class Job:
    def __init__(self, kind: str):
        self.kind = kind
        self.state = "idle"             # idle | running | done | failed
        self.started_at: Optional[str] = None
        self.finished_at: Optional[str] = None
        self.message: Optional[str] = None
        self.message_msg: Optional[dict] = None     # the message for the web app ({code, params, text}); None for an error's own text
        self.results: list = []
        self.log: list[str] = []
        self.url: Optional[str] = None  # connect: the bank's login page
        self.auth_state: Optional[str] = None  # remote connect: the one-time state its /callback must carry (never returned)
        self.last_state: Optional[str] = None  # remote connect: the state already used or expired, and what its page said
        self.last_outcome: Optional[tuple] = None
        self.extra: dict = {}

    def to_dict(self) -> dict:
        return {"kind": self.kind, "state": self.state, "started_at": self.started_at,
                "finished_at": self.finished_at, "message": self.message, "message_msg": self.message_msg, "results": self.results,
                "log": self.log[-30:], "url": self.url, **self.extra}


TOO_LATE = "The bank login took too long, so this connection was given up: start it again from the app."


class Busy(RuntimeError):
    pass


class Jobs:
    def __init__(self, state, inline: bool = False):
        self.state = state
        self.inline = inline                       # tests: run the job in the calling thread
        self.sync_job = Job("sync")
        self.auth_job = Job("connect")
        self._lock = threading.Lock()

    def _expired(self, job: Job) -> bool:
        """A remote connect waits for the bank's redirect; past [callback] timeout it is given up (she never came back)."""
        if job.state != "running" or not job.auth_state or not job.started_at:
            return False
        age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(job.started_at)
        if age.total_seconds() <= self.state.cfg.callback_timeout:
            return False
        msg = server_msg("job.authIncomplete", "the authorisation did not complete: the bank login was not completed in time",
                         detail="the bank login was not completed in time")
        job.last_state, job.last_outcome = job.auth_state, (False, "Connection failed", TOO_LATE)
        job.state, job.message, job.message_msg, job.auth_state, job.finished_at = "failed", msg["text"], msg, None, _now()
        return True

    def expire_stale(self) -> None:
        with self._lock:
            self._expired(self.auth_job)

    def _start(self, job: Job, fn: Callable) -> None:
        with self._lock:
            if job.state == "running" and not self._expired(job):
                raise Busy(f"a {job.kind} is already running")
            job.__init__(job.kind)
            job.state, job.started_at = "running", _now()
        if self.inline:
            fn()
        else:
            threading.Thread(target=fn, daemon=True, name=f"coach-{job.kind}").start()

    # ------------------------------------------------------------ sync
    def start_sync(self, account: Optional[str] = None) -> Job:
        cfg = self.state.cfg
        job = self.sync_job

        def run():
            try:
                con = self.state.new_connection()
                try:
                    res = sync_all(con, EnableBankingClient.from_config(cfg), account, False, False,
                                   cfg.sync_daily_limit, out=job.log.append, memory_dir=cfg.memory_dir)
                    job.results = [{k: r.get(k) for k in ("uid", "bank", "status", "new", "pending", "note", "note_msg", "consent")
                                    if r.get(k) is not None} for r in res]
                    n_new = sum(r.get("new", 0) or 0 for r in res)
                    if n_new:
                        # what `coach schedule run` does without an LLM: parse the new rows, pair internal transfers
                        normalize_all(con, cfg.memory_dir)
                        from coach import transfers as transfers_mod
                        transfers_mod.match_transfers(con, cfg.transfer_window_days, auto_link=cfg.transfer_auto_link,
                                                      **transfers_mod.opts(cfg))
                    failed = sum(1 for r in res if r["status"] == "failed")
                    job.state = "failed" if failed and failed == len(res) else "done"
                    skipped = sum(1 for r in res if r["status"] == "skipped")
                    msg = server_msg("job.syncSummary", f"{n_new} new transaction(s); {skipped} account(s) skipped (daily limit); {failed} failed",
                                     count=n_new, skipped=skipped, failed=failed)
                    job.message, job.message_msg = msg["text"], msg
                finally:
                    con.close()
            except Exception as e:                      # noqa: BLE001 - reported to the page, never raised
                job.state, job.message = "failed", f"{type(e).__name__}: {str(e)[:200]}"
            finally:
                job.finished_at = _now()
                self.state.touch()
        self._start(job, run)
        return job

    # ------------------------------------------------------------ connect / reconnect
    def start_connect(self, bank: str, country: str, days: int, replaces: Optional[str] = None,
                      replace: bool = False, host: Optional[str] = None) -> Job:
        cfg = self.state.cfg
        loopback = cfg.require_redirect()
        redirect = cfg.redirect_for(host)              # the web app's own /callback when started through its remote host
        client = EnableBankingClient.from_config(cfg)           # validates the Enable Banking settings now
        job = self.auth_job
        # a clash (second consent for the same bank) is refused before anything starts
        con0 = self.state.new_connection()
        try:
            replaces = auth.check_single_consent(con0, bank, country, replace or bool(replaces)) or replaces
        finally:
            con0.close()

        if redirect != loopback:
            def run_remote():                          # no server to wait on: GET /callback finishes it (finish_remote)
                con = self.state.new_connection()
                try:
                    job.auth_state, job.url = auth.start_auth(con, client, cfg, bank, country, days, replaces, redirect=redirect)
                except Exception as e:                    # noqa: BLE001
                    job.state, job.message, job.finished_at = "failed", f"{type(e).__name__}: {str(e)[:200]}", _now()
                finally:
                    con.close()
            self._start(job, run_remote)
            return job

        def run():
            con = self.state.new_connection()
            try:
                def open_url(url: str):                       # the page opens it: the server never launches a browser
                    job.url = url

                code = auth.connect_flow(con, client, cfg, bank, country, days, replaces, no_server=False,
                                         no_browser=False, open_browser=open_url,
                                         out=lambda m="": job.log.append(str(m)))
                job.state = "done" if code == 0 else "failed"
                if code == 0:
                    msg = server_msg("job.connected", "connected")
                elif job.log:                            # the last line of the flow's own output (English), as it is
                    msg = server_msg("job.authIncomplete", "the authorisation did not complete: " + job.log[-1], detail=job.log[-1])
                else:
                    msg = server_msg("job.authIncompleteTerminal", "the authorisation did not complete: see the terminal")
                job.message, job.message_msg = msg["text"], msg
            except Exception as e:                        # noqa: BLE001
                job.state, job.message = "failed", f"{type(e).__name__}: {str(e)[:200]}"
            finally:
                job.finished_at = _now()
                con.close()
                self.state.touch()
        self._start(job, run)
        return job

    def finish_remote(self, params: dict) -> tuple[bool, str, str]:
        """The bank's redirect to the web app's /callback: (ok, page title, page message). Authorised by the one-time state
        of the running remote connect only (the session cookie is SameSite=Strict: the bank's redirect does not carry it)."""
        job, cfg = self.auth_job, self.state.cfg
        with self._lock:
            self._expired(job)
            st = params.get("state")
            if st and st == job.last_state and job.last_outcome:     # a reload, or the bank's redirect after the timeout
                return job.last_outcome
            if job.state != "running" or not job.auth_state or st != job.auth_state:
                return False, "Connection failed", "Unknown or already used address: it was not started by the running connection."
            job.auth_state, job.last_state = None, st    # claimed: a reload gets the outcome below, never a second exchange

        def end(ok: bool, title: str, text: str) -> tuple[bool, str, str]:
            if ok:
                msg = server_msg("job.connected", "connected")
            else:
                msg = server_msg("job.authIncomplete", "the authorisation did not complete: " + text, detail=text)
            job.state, job.message, job.message_msg, job.finished_at = ("done" if ok else "failed"), msg["text"], msg, _now()
            job.last_outcome = (ok, title, text)
            self.state.touch()
            return ok, title, text

        if "error" in params:
            return end(False, "Connection failed", "The bank reported an error or the login was cancelled; nothing was connected.")
        if not params.get("code"):
            return end(False, "Connection failed", "The redirect carried no authorisation code.")
        con = self.state.new_connection()
        try:
            info = auth.complete_auth(con, EnableBankingClient.from_config(cfg), params["code"], st)
        except Exception as e:                          # noqa: BLE001 - the page never shows the bank's body (it could echo the code)
            job.log.append(auth._friendly(e))
            return end(False, "Connection failed", "Completing the session failed: start the connection again.")
        finally:
            con.close()
        if not info["accounts"]:
            return end(False, "No accounts shared", auth.NO_ACCOUNTS.format(bank=info["bank"]))
        auth.print_completion(info, job.log.append)
        return end(True, "Bank connected", f"{info['bank']} connected.")

    def reconnect_args(self, target: str) -> tuple[str, str, str]:
        """(bank, country, session id) of the consent to renew."""
        con = self.state.new_connection()
        try:
            c = auth.find_session(con, target)
            return c.bank, c.country, c.session_id
        finally:
            con.close()
