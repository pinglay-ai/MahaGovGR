"""
turso_http.py
================================================================================
Zero-binary pure-HTTPS DBAPI 2.0 driver and SQLAlchemy SQLite dialect
(`sqlite+tursohttp`) speaking Turso's Hrana `/v2/pipeline` protocol.

Designed for Vercel Serverless (`bom1`) and GitHub Actions so Python functions
connect to Turso Cloud without native Rust `libsql` wheels or writable disk.
================================================================================
"""

from __future__ import annotations

import base64
import datetime
import decimal
import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    import requests as _requests
except ImportError:  # pragma: no cover
    _requests = None  # type: ignore[assignment]

from sqlalchemy.dialects import registry
from sqlalchemy.dialects.sqlite.pysqlite import SQLiteDialect_pysqlite
from sqlalchemy.pool import NullPool

# ------------------------------------------------------------------------------
# PEP 249 (DBAPI 2.0) Module Globals & Exceptions
# ------------------------------------------------------------------------------

apilevel = "2.0"
threadsafety = 2
paramstyle = "qmark"

# SQLAlchemy's SQLite dialect inspects sqlite_version_info / version_info
version = "1.0.0"
version_info = (1, 0, 0)
sqlite_version = "3.45.0"
sqlite_version_info = (3, 45, 0)
PARSE_DECLTYPES = 1
PARSE_COLNAMES = 2


class Warning(Exception):  # noqa: A001
    pass


class Error(Exception):
    pass


class InterfaceError(Error):
    pass


class DatabaseError(Error):
    pass


class DataError(DatabaseError):
    pass


class OperationalError(DatabaseError):
    pass


class IntegrityError(DatabaseError):
    pass


class InternalError(DatabaseError):
    pass


class ProgrammingError(DatabaseError):
    pass


class NotSupportedError(DatabaseError):
    pass


# PEP 249 Type Constructors & Singletons
Date = datetime.date
Time = datetime.time
Timestamp = datetime.datetime


def DateFromTicks(ticks: float) -> datetime.date:
    return Date(*time.localtime(ticks)[:3])


def TimeFromTicks(ticks: float) -> datetime.time:
    return Time(*time.localtime(ticks)[3:6])


def TimestampFromTicks(ticks: float) -> datetime.datetime:
    return Timestamp(*time.localtime(ticks)[:6])


def Binary(data: bytes | bytearray | memoryview) -> bytes:
    return bytes(data)


STRING = "STRING"
BINARY = "BINARY"
NUMBER = "NUMBER"
DATETIME = "DATETIME"
ROWID = "ROWID"


# ------------------------------------------------------------------------------
# URL Normalization & Hrana Value Codec
# ------------------------------------------------------------------------------

def resolve_pipeline_endpoint(
    raw_url: str,
    scheme_override: Optional[str] = None,
) -> Tuple[str, Optional[str]]:
    """
    Normalizes a Turso URL (`libsql://host`, `https://host`, `http://host`,
    `sqlite+tursohttp://host`, or bare `host`) into:
      (`https://<host>/v2/pipeline`, optional_auth_token)
    """
    cleaned = (raw_url or "").strip()
    if not cleaned:
        raise InterfaceError("Empty Turso database URL")

    if "://" not in cleaned:
        cleaned = f"https://{cleaned}"

    parsed = urllib.parse.urlsplit(cleaned)
    orig_scheme = parsed.scheme.lower()

    if scheme_override:
        http_scheme = scheme_override.lower()
    elif orig_scheme in ("http", "sqlite+tursohttp+http"):
        http_scheme = "http"
    else:
        http_scheme = "https"

    host = parsed.hostname or ""
    if not host and parsed.path:
        # Handle cases like sqlite+tursohttp:///my-host.turso.io
         candidate = parsed.path.lstrip("/").split("/", 1)[0]
         host = candidate

    if not host:
        raise InterfaceError(f"Could not extract hostname from Turso URL: {raw_url!r}")

    netloc = f"{host}:{parsed.port}" if parsed.port else host

    query_params = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
    if "scheme" in query_params and not scheme_override:
        q_scheme = query_params["scheme"][0].lower()
        if q_scheme in ("http", "https"):
            http_scheme = q_scheme

    token: Optional[str] = None
    for key in ("authToken", "auth_token", "jwt"):
        if key in query_params and query_params[key]:
            token = query_params[key][0]
            break
    if not token and parsed.password:
        token = urllib.parse.unquote(parsed.password)

    path = parsed.path.rstrip("/")
    if not path or path == f"/{host}":
        pipeline_path = "/v2/pipeline"
    elif path.endswith("/v2/pipeline"):
        pipeline_path = path
    else:
        pipeline_path = f"{path}/v2/pipeline"

    endpoint = f"{http_scheme}://{netloc}{pipeline_path}"
    return endpoint, token


def build_sqlalchemy_turso_url(
    turso_url: str,
    auth_token: Optional[str] = None,
) -> str:
    """
    Builds a `sqlite+tursohttp://<host>?...` SQLAlchemy URL from `TURSO_DATABASE_URL`
    and `TURSO_AUTH_TOKEN`.
    """
    endpoint, inline_token = resolve_pipeline_endpoint(turso_url)
    parsed = urllib.parse.urlsplit(endpoint)
    netloc = parsed.netloc
    effective_token = (auth_token or inline_token or "").strip()

    params: Dict[str, str] = {}
    if parsed.scheme == "http":
        params["scheme"] = "http"
    if effective_token:
        params["authToken"] = effective_token

    query_str = f"?{urllib.parse.urlencode(params)}" if params else ""
    return f"sqlite+tursohttp://{netloc}{query_str}"


def encode_hrana_value(val: Any) -> Dict[str, Any]:
    """Converts a Python parameter value into a Turso Hrana v2 Value object."""
    if val is None:
        return {"type": "null"}
    if isinstance(val, bool):
        return {"type": "integer", "value": "1" if val else "0"}
    if isinstance(val, int):
        return {"type": "integer", "value": str(val)}
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return {"type": "null"}
        return {"type": "float", "value": val}
    if isinstance(val, decimal.Decimal):
        return {"type": "float", "value": float(val)}
    if isinstance(val, (bytes, bytearray, memoryview)):
        return {
            "type": "blob",
            "base64": base64.b64encode(bytes(val)).decode("ascii"),
        }
    if isinstance(val, datetime.datetime):
        return {"type": "text", "value": val.isoformat(" ")}
    if isinstance(val, datetime.date):
        return {"type": "text", "value": val.isoformat()}
    if isinstance(val, datetime.time):
        return {"type": "text", "value": val.isoformat()}
    return {"type": "text", "value": str(val)}


def decode_hrana_value(cell: Any) -> Any:
    """Converts a Turso Hrana v2 Value object back into a Python value."""
    if cell is None or not isinstance(cell, Mapping):
        return cell
    vtype = cell.get("type")
    if vtype == "null":
        return None
    if vtype == "integer":
        return int(cell["value"])
    if vtype == "float":
        return float(cell["value"])
    if vtype == "text":
        return str(cell.get("value", ""))
    if vtype == "blob":
        b64 = cell.get("base64")
        if b64 is None:
            b64 = cell.get("value", "")
        if isinstance(b64, str):
            return base64.b64decode(b64)
        return bytes(b64)
    return cell.get("value")


def build_hrana_stmt(sql: str, parameters: Any = None) -> Dict[str, Any]:
    """Shapes a Hrana v2 `stmt` dictionary with positional or named parameters."""
    stmt: Dict[str, Any] = {"sql": sql}
    if parameters is None:
        return stmt

    if isinstance(parameters, Mapping):
        if parameters:
            stmt["named_args"] = [
                {
                    "name": str(k).lstrip(":@$"),
                    "value": encode_hrana_value(v),
                }
                for k, v in parameters.items()
            ]
    elif isinstance(parameters, Sequence) and not isinstance(parameters, (str, bytes, bytearray)):
        if len(parameters) > 0:
            stmt["args"] = [encode_hrana_value(v) for v in parameters]
    else:
        raise ProgrammingError(f"Unsupported query parameters type: {type(parameters)!r}")

    return stmt


# ------------------------------------------------------------------------------
# HTTPS Pipeline Transport
# ------------------------------------------------------------------------------

def _http_post_json(
    url: str,
    headers: Dict[str, str],
    payload: Dict[str, Any],
    timeout: float = 20.0,
) -> Dict[str, Any]:
    """
    Executes `POST <url>` with JSON body and returns parsed JSON response.
    Uses `requests` when installed, with `urllib.request` fallback.
    """
    if _requests is not None:
        try:
            resp = _requests.post(url, headers=headers, json=payload, timeout=timeout)
        except Exception as exc:
            raise OperationalError(f"Turso HTTP transport failed for {url}: {exc}") from exc

        if resp.status_code >= 400:
            body_preview = (resp.text or "")[:500]
            raise OperationalError(
                f"Turso HTTP {resp.status_code} from {url}: {body_preview}"
            )
        try:
            return resp.json()
        except Exception as exc:
            raise OperationalError(f"Invalid JSON from Turso {url}: {exc}") from exc

    body_bytes = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body_bytes, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        raise OperationalError(
            f"Turso HTTP {exc.code} from {url}: {err_body or exc.reason}"
        ) from exc
    except Exception as exc:
        raise OperationalError(f"Turso HTTP transport failed for {url}: {exc}") from exc


def _raise_for_hrana_error(err_obj: Mapping[str, Any]) -> None:
    msg = str(err_obj.get("message") or "Unknown Turso SQLite error")
    code = str(err_obj.get("code") or "").upper()
    combined = f"{code}: {msg}" if code else msg
    upper = combined.upper()
    if "CONSTRAINT" in upper or "UNIQUE" in upper or "FOREIGN KEY" in upper or "NOT NULL" in upper:
        raise IntegrityError(combined)
    if "SYNTAX" in upper or "NO SUCH COLUMN" in upper:
        raise OperationalError(combined)
    raise DatabaseError(combined)


# ------------------------------------------------------------------------------
# PEP 249 Connection & Cursor
# ------------------------------------------------------------------------------

def _is_dml_sql(sql: str) -> bool:
    cleaned = sql.lstrip()
    while cleaned.startswith("--"):
        nl = cleaned.find("\n")
        cleaned = cleaned[nl + 1 :].lstrip() if nl != -1 else ""
    first_tok = cleaned.split(None, 1)[0].upper() if cleaned else ""
    return first_tok in ("INSERT", "UPDATE", "DELETE", "REPLACE")


class TursoCursor:
    """DBAPI 2.0 Cursor backed by Turso Hrana `/v2/pipeline`."""

    def __init__(self, connection: TursoConnection) -> None:
        self.connection = connection
        self.description: Optional[Tuple[Tuple[Any, ...], ...]] = None
        self.rowcount: int = -1
        self.lastrowid: Optional[int] = None
        self.arraysize: int = 1
        self._rows: List[Tuple[Any, ...]] = []
        self._pos: int = 0
        self._closed: bool = False

    def _check_open(self) -> None:
        if self._closed or self.connection._closed:
            raise ProgrammingError("Cursor or parent connection is closed")

    def _reset_result(self) -> None:
        self.description = None
        self.rowcount = 0
        self._rows = []
        self._pos = 0

    def execute(self, operation: str, parameters: Any = None) -> TursoCursor:
        self._check_open()
        sql_stripped = operation.strip()
        upper_kw = sql_stripped.rstrip(";").strip().upper()

        if upper_kw in ("BEGIN", "BEGIN TRANSACTION", "BEGIN IMMEDIATE", "BEGIN DEFERRED", "BEGIN EXCLUSIVE"):
            self.connection.begin(upper_kw)
            self._reset_result()
            return self
        if upper_kw in ("COMMIT", "END", "END TRANSACTION"):
            self.connection.commit()
            self._reset_result()
            return self
        if upper_kw == "ROLLBACK":
            self.connection.rollback()
            self._reset_result()
            return self

        stmt = build_hrana_stmt(operation, parameters)
        if self.connection.transactional and not self.connection._in_tx and _is_dml_sql(sql_stripped):
            self.connection._in_tx = True
            results = self.connection.execute_pipeline(
                [{"type": "execute", "stmt": {"sql": "BEGIN"}}, {"type": "execute", "stmt": stmt}],
                close_stream=False,
            )
            exec_res = results[-1]
        else:
            results = self.connection.execute_pipeline(
                [{"type": "execute", "stmt": stmt}],
                close_stream=not self.connection._in_tx,
            )
            exec_res = results[0]

        cols = exec_res.get("cols") or []
        raw_rows = exec_res.get("rows") or []

        if cols:
            self.description = tuple(
                (col.get("name", ""), col.get("decltype"), None, None, None, None, None)
                for col in cols
            )
        else:
            self.description = None

        self._rows = [
            tuple(decode_hrana_value(cell) for cell in row)
            for row in raw_rows
        ]
        self._pos = 0

        affected = exec_res.get("affected_row_count")
        self.rowcount = int(affected) if affected is not None else -1

        last_id = exec_res.get("last_insert_rowid")
        self.lastrowid = int(last_id) if last_id is not None else None
        return self

    def executemany(self, operation: str, seq_of_parameters: Sequence[Any]) -> TursoCursor:
        self._check_open()
        params_list = list(seq_of_parameters)
        if not params_list:
            self.description = None
            self.rowcount = 0
            self._rows = []
            self._pos = 0
            return self

        requests_batch = [
            {"type": "execute", "stmt": build_hrana_stmt(operation, params)}
            for params in params_list
        ]
        if self.connection.transactional and not self.connection._in_tx and _is_dml_sql(operation):
            self.connection._in_tx = True
            results = self.connection.execute_pipeline(
                [{"type": "execute", "stmt": {"sql": "BEGIN"}}, *requests_batch],
                close_stream=False,
            )[1:]
        else:
            results = self.connection.execute_pipeline(
                requests_batch,
                close_stream=not self.connection._in_tx,
            )

        total_affected = 0
        last_id: Optional[int] = None
        for res in results:
            if res.get("affected_row_count") is not None:
                total_affected += int(res["affected_row_count"])
            if res.get("last_insert_rowid") is not None:
                last_id = int(res["last_insert_rowid"])

        self.description = None
        self.rowcount = total_affected
        self.lastrowid = last_id
        self._rows = []
        self._pos = 0
        return self

    def executescript(self, sql_script: str) -> TursoCursor:
        self._check_open()
        statements = [s.strip() for s in sql_script.split(";") if s.strip()]
        if not statements:
            return self
        requests_batch = [
            {"type": "execute", "stmt": {"sql": stmt}}
            for stmt in statements
        ]
        self.connection.execute_pipeline(requests_batch)
        self.description = None
        self._rows = []
        self._pos = 0
        return self

    def fetchone(self) -> Optional[Tuple[Any, ...]]:
        if self._closed:
            raise ProgrammingError("Cursor is closed")
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchmany(self, size: Optional[int] = None) -> List[Tuple[Any, ...]]:
        if self._closed:
            raise ProgrammingError("Cursor is closed")
        count = self.arraysize if size is None else size
        chunk = self._rows[self._pos : self._pos + count]
        self._pos += len(chunk)
        return chunk

    def fetchall(self) -> List[Tuple[Any, ...]]:
        if self._closed:
            raise ProgrammingError("Cursor is closed")
        remaining = self._rows[self._pos :]
        self._pos = len(self._rows)
        return remaining

    def setinputsizes(self, sizes: Any) -> None:
        pass

    def setoutputsize(self, size: Any, column: Any = None) -> None:
        pass

    def close(self) -> None:
        self._closed = True
        self._rows = []

    def __iter__(self):
        while True:
            row = self.fetchone()
            if row is None:
                break
            yield row

    def __enter__(self) -> TursoCursor:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()


class TursoConnection:
    """DBAPI 2.0 Connection speaking Turso Hrana `/v2/pipeline` over HTTPS."""

    def __init__(
        self,
        url: str,
        auth_token: Optional[str] = None,
        timeout: float = 20.0,
        scheme: Optional[str] = None,
        transport: Optional[Callable[[str, Dict[str, str], Dict[str, Any], float], Dict[str, Any]]] = None,
        transactional: bool = False,
    ) -> None:
        endpoint, inline_token = resolve_pipeline_endpoint(url, scheme_override=scheme)
        self.endpoint_url = endpoint
        self.auth_token = (
            auth_token
            or inline_token
            or os.getenv("TURSO_AUTH_TOKEN", "")
        ).strip()
        self.timeout = float(timeout)
        self._transport = transport or _http_post_json
        self._closed = False
        self.transactional = bool(transactional)
        self.isolation_level: Optional[str] = "" if self.transactional else None
        self._in_tx = False
        self._baton: Optional[str] = None
        self._stream_url: Optional[str] = None

    def _clear_tx_state(self) -> None:
        self._in_tx = False
        self._baton = None
        self._stream_url = None

    def execute_pipeline(
        self,
        step_requests: List[Dict[str, Any]],
        close_stream: Optional[bool] = None,
    ) -> List[Dict[str, Any]]:
        if self._closed:
            raise ProgrammingError("Cannot execute on a closed TursoConnection")

        should_close = (not self._in_tx) if close_stream is None else bool(close_stream)
        headers: Dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"

        payload: Dict[str, Any] = {
            "requests": [*step_requests, {"type": "close"}] if should_close else list(step_requests),
        }
        if self._baton:
            payload["baton"] = self._baton

        target_url = self._stream_url or self.endpoint_url
        try:
            response_data = self._transport(target_url, headers, payload, self.timeout)
        except Exception:
            if should_close:
                self._clear_tx_state()
            raise

        if should_close:
            self._clear_tx_state()
        else:
            new_baton = response_data.get("baton")
            self._baton = str(new_baton) if new_baton else None
            base_url = response_data.get("base_url")
            if base_url:
                self._stream_url = resolve_pipeline_endpoint(str(base_url))[0]
            if not self._baton:
                self._in_tx = False

        raw_results = response_data.get("results")
        if not isinstance(raw_results, list):
            if "error" in response_data and isinstance(response_data["error"], Mapping):
                _raise_for_hrana_error(response_data["error"])
            raise OperationalError(f"Malformed Hrana pipeline response: {response_data!r}")

        parsed_exec_results: List[Dict[str, Any]] = []
        for idx, item in enumerate(raw_results):
            rtype = item.get("type")
            if rtype == "error":
                _raise_for_hrana_error(item.get("error") or {})
            elif rtype == "ok":
                inner = item.get("response") or {}
                if inner.get("type") == "execute":
                    parsed_exec_results.append(inner.get("result") or {})
                elif idx < len(step_requests) and step_requests[idx].get("type") == "execute":
                    parsed_exec_results.append(inner.get("result") or {})

        return parsed_exec_results

    def begin(self, begin_sql: str = "BEGIN") -> None:
        if self._closed:
            raise ProgrammingError("Connection is closed")
        if self._in_tx:
            return
        self._in_tx = True
        self.execute_pipeline([{"type": "execute", "stmt": {"sql": begin_sql}}], close_stream=False)

    def cursor(self) -> TursoCursor:
        if self._closed:
            raise ProgrammingError("Connection is closed")
        return TursoCursor(self)

    def execute(self, operation: str, parameters: Any = None) -> TursoCursor:
        cur = self.cursor()
        cur.execute(operation, parameters)
        return cur

    def commit(self) -> None:
        if self._closed:
            raise ProgrammingError("Connection is closed")
        if self._in_tx:
            self.execute_pipeline([{"type": "execute", "stmt": {"sql": "COMMIT"}}], close_stream=True)

    def rollback(self) -> None:
        if self._closed:
            raise ProgrammingError("Connection is closed")
        if self._in_tx:
            try:
                self.execute_pipeline([{"type": "execute", "stmt": {"sql": "ROLLBACK"}}], close_stream=True)
            except Exception:
                self._clear_tx_state()

    def close(self) -> None:
        if not self._closed and self._in_tx:
            self.rollback()
        self._closed = True

    # Compatibility hooks expected by SQLAlchemy's SQLiteDialect_pysqlite on_connect
    def create_function(self, *args: Any, **kwargs: Any) -> None:
        pass

    def create_aggregate(self, *args: Any, **kwargs: Any) -> None:
        pass

    def create_collation(self, *args: Any, **kwargs: Any) -> None:
        pass

    def __enter__(self) -> TursoConnection:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()


def connect(
    url: str,
    auth_token: Optional[str] = None,
    timeout: float = 20.0,
    scheme: Optional[str] = None,
    transport: Optional[Callable[..., Dict[str, Any]]] = None,
    transactional: bool = False,
    **kwargs: Any,
) -> TursoConnection:
    """PEP 249 module-level `connect()` factory for Turso Hrana HTTP."""
    return TursoConnection(
        url=url,
        auth_token=auth_token,
        timeout=timeout,
        scheme=scheme,
        transport=transport,
        transactional=transactional,
    )


# ------------------------------------------------------------------------------
# SQLAlchemy Dialect (`sqlite+tursohttp`)
# ------------------------------------------------------------------------------

class TursoHTTPDialect(SQLiteDialect_pysqlite):
    """
    SQLAlchemy SQLite dialect routing all queries over HTTPS to Turso `/v2/pipeline`.
    Inherits SQLite type compilers (Date/DateTime ISO adapters, JSON, RETURNING)
    while replacing local file `sqlite3` sockets with stateless HTTPS calls.
    """

    name = "sqlite"
    driver = "tursohttp"
    supports_statement_cache = True
    poolclass = NullPool

    @classmethod
    def import_dbapi(cls) -> Any:
        import sys
        return sys.modules[__name__]

    def on_connect(self) -> Optional[Callable[[Any], None]]:
        # Skip pysqlite local UDF registration (`regexp`/`floor`) over HTTP
        return None

    def create_connect_args(self, url: Any) -> Tuple[List[Any], Dict[str, Any]]:
        query = dict(url.query) if url.query else {}
        auth_token = (
            query.get("authToken")
            or query.get("auth_token")
            or url.password
            or os.getenv("TURSO_AUTH_TOKEN", "")
        )
        scheme = query.get("scheme")
        timeout = float(query.get("timeout", 20.0))

        host = url.host or ""
        if not host and url.database:
            host = str(url.database).lstrip("/")
        port_suffix = f":{url.port}" if url.port else ""
        base_scheme = scheme if scheme in ("http", "https") else "https"
        target_url = f"{base_scheme}://{host}{port_suffix}"

        kwargs: Dict[str, Any] = {
            "url": target_url,
            "auth_token": auth_token,
            "timeout": timeout,
            "transactional": True,
        }
        if scheme:
            kwargs["scheme"] = scheme
        return [], kwargs

    def _get_server_version_info(self, connection: Any) -> Tuple[int, ...]:
        return sqlite_version_info

    def do_ping(self, dbapi_connection: Any) -> bool:
        try:
            cur = dbapi_connection.cursor()
            cur.execute("SELECT 1")
            cur.close()
            return True
        except Exception:
            return False

    def is_disconnect(self, e: Exception, connection: Any, cursor: Any) -> bool:
        return isinstance(e, OperationalError) and "Turso HTTP transport failed" in str(e)


def register_turso_dialect() -> None:
    """Idempotently registers `sqlite+tursohttp` with SQLAlchemy's dialect registry."""
    registry.register("sqlite.tursohttp", "turso_http", "TursoHTTPDialect")


register_turso_dialect()
