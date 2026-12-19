# Mitiget Backend Development Exercise — Challenge 4 Solution

**Selected Challenge:** Challenge 4 — Audit Finding to Corrective Action Workflow  
**Stack:** Python, Django 6.1, Django REST Framework, PostgreSQL (with SQLite fallback for local testing), `drf-spectacular` (OpenAPI/Swagger)

---

## 1. Architecture & Design Justifications

### 1.1 Models (`audit/models.py`)
- **`Tenant`**: Stores each organization's name and IANA `timezone` (defaulting to `Africa/Lagos`), validated against `zoneinfo.available_timezones()`.
- **`Finding`**: Represents an internal audit finding with `severity` (`low`, `moderate`, `high`, `critical`), `state` (`draft`, `open`, `in_progress`, `pending_verification`, `verified`, `closed`), and an integer `version` field for optimistic concurrency control.
- **`CorrectiveAction`**: Linked to a `Finding` and an `owner`, with a `due_date` (interpreted in the tenant's local timezone) and `status` (`pending`, `in_progress`, `completed`).
- **`FindingHistory` (Append-Only)**: Records `finding`, `actor`, `from_state`, `to_state`, `reason`, and `created_at`.
  - **Immutability Enforcement**: `FindingHistory.save()` raises `ValidationError` if `not self._state.adding`, `FindingHistory.delete()` raises `ValidationError`, and `AppendOnlyQuerySet` blocks bulk `.update()` and `.delete()`. `FindingHistoryAdmin` also disables add, change, and delete permissions.

### 1.2 State Machine Enforcement
- `Finding.VALID_TRANSITIONS` defines the legal state graph.
- `Finding.__init__` captures `_original_state`, and `Finding.clean()` / `Finding.save()` validate any state change against `VALID_TRANSITIONS`.
- Because `save()` calls `full_clean()`, **illegal transitions are impossible regardless of whether they are attempted via DRF views, Django Admin, management commands, or shell scripts**.

### 1.3 Concurrency Control (`audit/services.py`)
When two auditors click **"verify"** and **"reopen"** on the same finding simultaneously:
1. `transition_finding()` runs inside `transaction.atomic()`.
2. It acquires a row-level lock via `Finding.objects.select_for_update().get(pk=finding_id)` (pessimistic locking in PostgreSQL).
3. It checks `expected_version` (optimistic locking). The first request succeeds, increments `version`, and commits `Finding` + `FindingHistory` atomically.
4. The second request either fails the `expected_version` check (raising `ConflictError` -> **HTTP `409 Conflict`**) or fails the state transition check from the newly committed state.

### 1.4 Timezone-Aware Overdue Query (`Africa/Lagos` vs. `UTC`)
- The Django server runs in `UTC` (`TIME_ZONE = 'UTC'`, `USE_TZ = True`).
- `get_overdue_corrective_actions(tenant, now_utc)` converts `now_utc` to `ZoneInfo(tenant.timezone)` (e.g., `Africa/Lagos`, UTC+1) and extracts `local_today = now_local.date()`.
- Any incomplete `CorrectiveAction` with `due_date < local_today` is returned as overdue. For example, at `23:30 UTC` on Dec 18, it is already `00:30 WAT` on Dec 19 in Lagos, so items due Dec 18 are immediately flagged as overdue.

---

## 2. API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET/POST` | `/api/tenants/` | List or create tenants |
| `GET/POST` | `/api/findings/` | List or create audit findings |
| `POST` | `/api/findings/{id}/transition/` | Transition finding state (`target_state`, `reason`, `expected_version`) |
| `GET` | `/api/findings/{id}/history/` | View append-only audit trail |
| `GET` | `/api/findings/{id}/suggest-actions/` | AI/heuristic corrective action suggestions |
| `GET/POST` | `/api/corrective-actions/` | List or create corrective actions |
| `GET` | `/api/corrective-actions/overdue/?tenant_id=<id>` | Timezone-aware overdue corrective actions |
| `GET` | `/api/docs/` | Interactive Swagger UI |

---

## 3. Setup & Running Tests

```bash
# 1. Create and activate virtual environment
python -m venv .venv
.venv\Scripts\activate  # Windows

# 2. Install dependencies
pip install -r requirements.txt

# 3. (Optional) Start PostgreSQL via Docker
docker compose up -d

# 4. Run migrations & tests
python manage.py migrate
python manage.py test audit
```
