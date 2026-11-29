"""SP 0.4.98 의 온톨로지 모듈을 들인다(ADR 0015) — 옛 가벼운 수신 표를 지우고 SP 의 표를 세운다.

표 · 칸 · 색인 · 제약은 **모델에서** 자동 생성했다(`alembic revision --autogenerate`, SimEngBay
0012 의 DB 에 대고). 모델에 안 드러나는 것 — 확장 셋 · SQL 함수 · 트리거 · 확장 통계 — 은 SP
`3196156` 의 마이그레이션을 끝까지(0106) 올린 DB 에서 **최종 정의를 그대로** 뽑아 박았다
(`pg_get_functiondef` · `pg_get_triggerdef` · `pg_get_statisticsobjdef`, 2026-11-19). SP 는 그
정의를 마이그레이션 여러 개에 걸쳐 고쳐 왔다(`object_refs_updated` 는 세 번) — 이 플랫폼은 한
번에 최종 판으로 선다. SP v0.4.111(`f530538`) 따라잡기(2026-11-29)에서 0107(정의 제안 표
`ontology_proposals`)을 접었다 — 그 뒤로 SP 마이그레이션은 없다.

- **pgvector 는 superuser 만 만든다**(SP ADR 0050) — 운영은 `deploy.sh` 가, 개발 PC 는
  `sudo ./scripts/dev_pgvector.sh` 가 먼저 만든다. 없으면 여기서 할 일을 말하며 멈춘다 — 그 표
  (`object_embeddings`)만 건너뛰면 나중에 확장을 깔아도 마이그레이션은 이미 지나가 표가 안 생긴다.
  뜻으로 찾기 자체는 기본으로 꺼져 있다(`EMBEDDING_BACKEND=off`) — 표만 선다.
- 옛 수신 표 넷(`ontology_*`)은 지운다 — 받은 자료는 코어 구독이 다시 받는다(ADR 0015).
- 함수 몸체는 `exec_driver_sql` 로 보낸다 — `text()` 를 지나면 `:name` 꼴이 바인드로 읽힌다.

Revision ID: 0015_sp_ontology
Revises: 0014_notice_seeds
Create Date: 2026-11-19 23:21:41.087759
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015_sp_ontology"
down_revision: str | Sequence[str] | None = "0014_notice_seeds"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 그날의 사본 — 앱 코드를 import 하지 않는다(`app/shared/vectors.py` 와 같은 값 · 같은 말).
SCHEMA = "extensions"
DIM = 1024
MISSING = (
    "pgvector 확장이 없습니다(SP ADR 0050) — 확장은 postgres 계정만 만듭니다. "
    "운영: sudo ./deploy.sh pgvector · 개발 PC: sudo ./scripts/dev_pgvector.sh — 그 뒤 다시 갱신"
)


class _Vector(sa.types.UserDefinedType):  # type: ignore[type-arg]
    """`extensions.vector(1024)` — 그날의 사본(`vectors.Vector`)."""

    cache_ok = True

    def get_col_spec(self, **_kw: object) -> str:
        return f"{SCHEMA}.vector({DIM})"


def _ensure_vector() -> None:
    bind = op.get_bind()
    found = bind.execute(
        sa.text(
            "SELECT extversion, extnamespace::regnamespace::text FROM pg_extension "
            "WHERE extname = 'vector'"
        )
    ).first()
    superuser = bind.execute(
        sa.text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
    ).scalar()
    if found is None and superuser:
        op.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
        op.execute(f"GRANT USAGE ON SCHEMA {SCHEMA} TO PUBLIC")
        op.execute(f"CREATE EXTENSION vector SCHEMA {SCHEMA}")
        return
    if found is None:
        raise RuntimeError(MISSING)
    if found[1] != SCHEMA:
        raise RuntimeError(
            f"pgvector 가 {found[1]} 스키마에 있습니다 — {SCHEMA} 로 옮기세요(dev_pgvector.sh)."
        )


#: SP 0.4.98 DB 의 함수(`pg_get_functiondef`). 몸체가 표를 읽는 plpgsql 은 만들 때 검사하지 않고,
#: 색인 식이 부르는 SQL 함수(`sp_bigrams` …)는 표보다 먼저 서야 한다 — 그래서 전부 앞에.
#: SQL 함수는 만들 때 몸체를 검사하므로 **부르는 함수보다 뒤에** — `sp_revision` 이
#: `sp_lineage_stale` 앞(이름 차례로 두었다가 버리는 DB 에서 올리기가 멈췄다, 2026-11-29).
FUNCTIONS: tuple[str, ...] = (
    "CREATE OR REPLACE FUNCTION public.attachments_follow_object()\n RETURNS trigger\n LANGUAGE plpgsql\nAS $function$\nBEGIN\n    UPDATE attachments SET workspace_id = NEW.owner_workspace_id\n     WHERE owner_table = 'objects' AND owner_id = NEW.id\n       AND workspace_id IS DISTINCT FROM NEW.owner_workspace_id;\n    RETURN NULL;\nEND $function$",
    "CREATE OR REPLACE FUNCTION public.object_refs_inserted()\n RETURNS trigger\n LANGUAGE plpgsql\nAS $function$\nBEGIN\n    INSERT INTO object_refs (src_id, src_type_id, key, dst_id)\n    \n    SELECT DISTINCT n.id, n.type_id, d.key, v.value::uuid\n      FROM new_rows n\n      JOIN property_defs d\n        ON d.owner_kind = 'type' AND d.owner_id = n.type_id\n       AND d.data_type = 'object_ref' \n      CROSS JOIN LATERAL jsonb_array_elements_text(\n          CASE jsonb_typeof(n.properties -> d.key)\n              WHEN 'array' THEN n.properties -> d.key\n              WHEN 'string' THEN jsonb_build_array(n.properties -> d.key)\n              ELSE '[]'::jsonb\n          END\n      ) AS v(value)\n     WHERE n.deleted_at IS NULL\n       AND v.value ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'\n    \n    ON CONFLICT DO NOTHING;\n    RETURN NULL;\nEND $function$",
    "CREATE OR REPLACE FUNCTION public.object_refs_redefined()\n RETURNS trigger\n LANGUAGE plpgsql\nAS $function$\nBEGIN\n    IF TG_OP IN ('UPDATE', 'DELETE') AND OLD.owner_kind = 'type'\n       AND OLD.data_type = 'object_ref' THEN\n        IF TG_OP = 'DELETE'\n           OR NEW.data_type IS DISTINCT FROM 'object_ref'\n           OR NEW.key IS DISTINCT FROM OLD.key\n           OR NEW.owner_id IS DISTINCT FROM OLD.owner_id THEN\n            DELETE FROM object_refs WHERE src_type_id = OLD.owner_id AND key = OLD.key;\n        END IF;\n    END IF;\n    IF TG_OP IN ('INSERT', 'UPDATE') AND NEW.owner_kind = 'type'\n       AND NEW.data_type = 'object_ref' THEN\n        IF TG_OP = 'INSERT'\n           OR OLD.data_type IS DISTINCT FROM 'object_ref'\n           OR OLD.key IS DISTINCT FROM NEW.key\n           OR OLD.owner_id IS DISTINCT FROM NEW.owner_id THEN\n            INSERT INTO object_refs (src_id, src_type_id, key, dst_id)\n            \n    SELECT DISTINCT n.id, n.type_id, d.key, v.value::uuid\n      FROM (SELECT * FROM objects WHERE type_id = NEW.owner_id) n\n      JOIN property_defs d\n        ON d.owner_kind = 'type' AND d.owner_id = n.type_id\n       AND d.data_type = 'object_ref' AND d.id = NEW.id\n      CROSS JOIN LATERAL jsonb_array_elements_text(\n          CASE jsonb_typeof(n.properties -> d.key)\n              WHEN 'array' THEN n.properties -> d.key\n              WHEN 'string' THEN jsonb_build_array(n.properties -> d.key)\n              ELSE '[]'::jsonb\n          END\n      ) AS v(value)\n     WHERE n.deleted_at IS NULL\n       AND v.value ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'\n    \n            ON CONFLICT DO NOTHING;\n        END IF;\n    END IF;\n    RETURN NULL;\nEND $function$",
    "CREATE OR REPLACE FUNCTION public.object_refs_updated()\n RETURNS trigger\n LANGUAGE plpgsql\nAS $function$\nBEGIN\n    -- 참조가 달라진 행의 달라진 줄만 — 비용 · 이름만 고친 갱신은 아무 줄도 안 건드린다.\n    -- 큰 문장은 그때그때 계획한다(굳은 한 줄짜리 계획으로 5천 줄을 돌면 39초, 2026-10-10).\n    IF (SELECT count(*) FROM new_rows) > 64 THEN\n        EXECUTE $sql$\n    WITH ch AS MATERIALIZED (\n        SELECT n.id, n.type_id, n.deleted_at, n.properties,\n               o.type_id AS old_type_id, o.deleted_at AS old_deleted_at,\n               o.properties AS old_properties,\n               (o.type_id IS DISTINCT FROM n.type_id\n                OR (o.deleted_at IS NULL) IS DISTINCT FROM (n.deleted_at IS NULL)) AS whole\n          FROM new_rows n\n          JOIN old_rows o ON o.id = n.id\n          LEFT JOIN (SELECT owner_id, array_agg(key::text) AS keys FROM property_defs WHERE owner_kind = 'type' AND data_type = 'object_ref' GROUP BY owner_id) k ON k.owner_id = n.type_id\n         WHERE o.type_id IS DISTINCT FROM n.type_id OR (o.deleted_at IS NULL) IS DISTINCT FROM (n.deleted_at IS NULL) OR (o.properties IS DISTINCT FROM n.properties AND EXISTS (SELECT 1 FROM unnest(k.keys) AS r(key) WHERE (o.properties -> r.key) IS DISTINCT FROM (n.properties -> r.key)))\n    )\n    DELETE FROM object_refs r\n     USING ((\n    SELECT DISTINCT n.id, n.type_id, d.key, v.value::uuid\n      FROM (SELECT id, old_type_id AS type_id, old_deleted_at AS deleted_at, old_properties AS properties, properties AS other, whole FROM ch) n\n      JOIN property_defs d\n        ON d.owner_kind = 'type' AND d.owner_id = n.type_id\n       AND d.data_type = 'object_ref' AND (n.whole OR (n.properties -> d.key) IS DISTINCT FROM (n.other -> d.key))\n      CROSS JOIN LATERAL jsonb_array_elements_text(\n          CASE jsonb_typeof(n.properties -> d.key)\n              WHEN 'array' THEN n.properties -> d.key\n              WHEN 'string' THEN jsonb_build_array(n.properties -> d.key)\n              ELSE '[]'::jsonb\n          END\n      ) AS v(value)\n     WHERE n.deleted_at IS NULL\n       AND v.value ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'\n    ) EXCEPT (\n    SELECT DISTINCT n.id, n.type_id, d.key, v.value::uuid\n      FROM (SELECT id, type_id, deleted_at, properties, old_properties AS other, whole FROM ch) n\n      JOIN property_defs d\n        ON d.owner_kind = 'type' AND d.owner_id = n.type_id\n       AND d.data_type = 'object_ref' AND (n.whole OR (n.properties -> d.key) IS DISTINCT FROM (n.other -> d.key))\n      CROSS JOIN LATERAL jsonb_array_elements_text(\n          CASE jsonb_typeof(n.properties -> d.key)\n              WHEN 'array' THEN n.properties -> d.key\n              WHEN 'string' THEN jsonb_build_array(n.properties -> d.key)\n              ELSE '[]'::jsonb\n          END\n      ) AS v(value)\n     WHERE n.deleted_at IS NULL\n       AND v.value ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'\n    ))\n           AS g (src_id, src_type_id, key, dst_id)\n     WHERE r.src_id = g.src_id AND r.key = g.key AND r.dst_id = g.dst_id\n        $sql$;\n        EXECUTE $sql$\n    WITH ch AS MATERIALIZED (\n        SELECT n.id, n.type_id, n.deleted_at, n.properties,\n               o.type_id AS old_type_id, o.deleted_at AS old_deleted_at,\n               o.properties AS old_properties,\n               (o.type_id IS DISTINCT FROM n.type_id\n                OR (o.deleted_at IS NULL) IS DISTINCT FROM (n.deleted_at IS NULL)) AS whole\n          FROM new_rows n\n          JOIN old_rows o ON o.id = n.id\n          LEFT JOIN (SELECT owner_id, array_agg(key::text) AS keys FROM property_defs WHERE owner_kind = 'type' AND data_type = 'object_ref' GROUP BY owner_id) k ON k.owner_id = n.type_id\n         WHERE o.type_id IS DISTINCT FROM n.type_id OR (o.deleted_at IS NULL) IS DISTINCT FROM (n.deleted_at IS NULL) OR (o.properties IS DISTINCT FROM n.properties AND EXISTS (SELECT 1 FROM unnest(k.keys) AS r(key) WHERE (o.properties -> r.key) IS DISTINCT FROM (n.properties -> r.key)))\n    )\n    INSERT INTO object_refs (src_id, src_type_id, key, dst_id)\n    (\n    SELECT DISTINCT n.id, n.type_id, d.key, v.value::uuid\n      FROM (SELECT id, type_id, deleted_at, properties, old_properties AS other, whole FROM ch) n\n      JOIN property_defs d\n        ON d.owner_kind = 'type' AND d.owner_id = n.type_id\n       AND d.data_type = 'object_ref' AND (n.whole OR (n.properties -> d.key) IS DISTINCT FROM (n.other -> d.key))\n      CROSS JOIN LATERAL jsonb_array_elements_text(\n          CASE jsonb_typeof(n.properties -> d.key)\n              WHEN 'array' THEN n.properties -> d.key\n              WHEN 'string' THEN jsonb_build_array(n.properties -> d.key)\n              ELSE '[]'::jsonb\n          END\n      ) AS v(value)\n     WHERE n.deleted_at IS NULL\n       AND v.value ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'\n    ) EXCEPT (\n    SELECT DISTINCT n.id, n.type_id, d.key, v.value::uuid\n      FROM (SELECT id, old_type_id AS type_id, old_deleted_at AS deleted_at, old_properties AS properties, properties AS other, whole FROM ch) n\n      JOIN property_defs d\n        ON d.owner_kind = 'type' AND d.owner_id = n.type_id\n       AND d.data_type = 'object_ref' AND (n.whole OR (n.properties -> d.key) IS DISTINCT FROM (n.other -> d.key))\n      CROSS JOIN LATERAL jsonb_array_elements_text(\n          CASE jsonb_typeof(n.properties -> d.key)\n              WHEN 'array' THEN n.properties -> d.key\n              WHEN 'string' THEN jsonb_build_array(n.properties -> d.key)\n              ELSE '[]'::jsonb\n          END\n      ) AS v(value)\n     WHERE n.deleted_at IS NULL\n       AND v.value ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'\n    )\n    ON CONFLICT DO NOTHING\n        $sql$;\n    ELSE\n    WITH ch AS MATERIALIZED (\n        SELECT n.id, n.type_id, n.deleted_at, n.properties,\n               o.type_id AS old_type_id, o.deleted_at AS old_deleted_at,\n               o.properties AS old_properties,\n               (o.type_id IS DISTINCT FROM n.type_id\n                OR (o.deleted_at IS NULL) IS DISTINCT FROM (n.deleted_at IS NULL)) AS whole\n          FROM new_rows n\n          JOIN old_rows o ON o.id = n.id\n          LEFT JOIN (SELECT owner_id, array_agg(key::text) AS keys FROM property_defs WHERE owner_kind = 'type' AND data_type = 'object_ref' GROUP BY owner_id) k ON k.owner_id = n.type_id\n         WHERE o.type_id IS DISTINCT FROM n.type_id OR (o.deleted_at IS NULL) IS DISTINCT FROM (n.deleted_at IS NULL) OR (o.properties IS DISTINCT FROM n.properties AND EXISTS (SELECT 1 FROM unnest(k.keys) AS r(key) WHERE (o.properties -> r.key) IS DISTINCT FROM (n.properties -> r.key)))\n    )\n    DELETE FROM object_refs r\n     USING ((\n    SELECT DISTINCT n.id, n.type_id, d.key, v.value::uuid\n      FROM (SELECT id, old_type_id AS type_id, old_deleted_at AS deleted_at, old_properties AS properties, properties AS other, whole FROM ch) n\n      JOIN property_defs d\n        ON d.owner_kind = 'type' AND d.owner_id = n.type_id\n       AND d.data_type = 'object_ref' AND (n.whole OR (n.properties -> d.key) IS DISTINCT FROM (n.other -> d.key))\n      CROSS JOIN LATERAL jsonb_array_elements_text(\n          CASE jsonb_typeof(n.properties -> d.key)\n              WHEN 'array' THEN n.properties -> d.key\n              WHEN 'string' THEN jsonb_build_array(n.properties -> d.key)\n              ELSE '[]'::jsonb\n          END\n      ) AS v(value)\n     WHERE n.deleted_at IS NULL\n       AND v.value ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'\n    ) EXCEPT (\n    SELECT DISTINCT n.id, n.type_id, d.key, v.value::uuid\n      FROM (SELECT id, type_id, deleted_at, properties, old_properties AS other, whole FROM ch) n\n      JOIN property_defs d\n        ON d.owner_kind = 'type' AND d.owner_id = n.type_id\n       AND d.data_type = 'object_ref' AND (n.whole OR (n.properties -> d.key) IS DISTINCT FROM (n.other -> d.key))\n      CROSS JOIN LATERAL jsonb_array_elements_text(\n          CASE jsonb_typeof(n.properties -> d.key)\n              WHEN 'array' THEN n.properties -> d.key\n              WHEN 'string' THEN jsonb_build_array(n.properties -> d.key)\n              ELSE '[]'::jsonb\n          END\n      ) AS v(value)\n     WHERE n.deleted_at IS NULL\n       AND v.value ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'\n    ))\n           AS g (src_id, src_type_id, key, dst_id)\n     WHERE r.src_id = g.src_id AND r.key = g.key AND r.dst_id = g.dst_id;\n    WITH ch AS MATERIALIZED (\n        SELECT n.id, n.type_id, n.deleted_at, n.properties,\n               o.type_id AS old_type_id, o.deleted_at AS old_deleted_at,\n               o.properties AS old_properties,\n               (o.type_id IS DISTINCT FROM n.type_id\n                OR (o.deleted_at IS NULL) IS DISTINCT FROM (n.deleted_at IS NULL)) AS whole\n          FROM new_rows n\n          JOIN old_rows o ON o.id = n.id\n          LEFT JOIN (SELECT owner_id, array_agg(key::text) AS keys FROM property_defs WHERE owner_kind = 'type' AND data_type = 'object_ref' GROUP BY owner_id) k ON k.owner_id = n.type_id\n         WHERE o.type_id IS DISTINCT FROM n.type_id OR (o.deleted_at IS NULL) IS DISTINCT FROM (n.deleted_at IS NULL) OR (o.properties IS DISTINCT FROM n.properties AND EXISTS (SELECT 1 FROM unnest(k.keys) AS r(key) WHERE (o.properties -> r.key) IS DISTINCT FROM (n.properties -> r.key)))\n    )\n    INSERT INTO object_refs (src_id, src_type_id, key, dst_id)\n    (\n    SELECT DISTINCT n.id, n.type_id, d.key, v.value::uuid\n      FROM (SELECT id, type_id, deleted_at, properties, old_properties AS other, whole FROM ch) n\n      JOIN property_defs d\n        ON d.owner_kind = 'type' AND d.owner_id = n.type_id\n       AND d.data_type = 'object_ref' AND (n.whole OR (n.properties -> d.key) IS DISTINCT FROM (n.other -> d.key))\n      CROSS JOIN LATERAL jsonb_array_elements_text(\n          CASE jsonb_typeof(n.properties -> d.key)\n              WHEN 'array' THEN n.properties -> d.key\n              WHEN 'string' THEN jsonb_build_array(n.properties -> d.key)\n              ELSE '[]'::jsonb\n          END\n      ) AS v(value)\n     WHERE n.deleted_at IS NULL\n       AND v.value ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'\n    ) EXCEPT (\n    SELECT DISTINCT n.id, n.type_id, d.key, v.value::uuid\n      FROM (SELECT id, old_type_id AS type_id, old_deleted_at AS deleted_at, old_properties AS properties, properties AS other, whole FROM ch) n\n      JOIN property_defs d\n        ON d.owner_kind = 'type' AND d.owner_id = n.type_id\n       AND d.data_type = 'object_ref' AND (n.whole OR (n.properties -> d.key) IS DISTINCT FROM (n.other -> d.key))\n      CROSS JOIN LATERAL jsonb_array_elements_text(\n          CASE jsonb_typeof(n.properties -> d.key)\n              WHEN 'array' THEN n.properties -> d.key\n              WHEN 'string' THEN jsonb_build_array(n.properties -> d.key)\n              ELSE '[]'::jsonb\n          END\n      ) AS v(value)\n     WHERE n.deleted_at IS NULL\n       AND v.value ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'\n    )\n    ON CONFLICT DO NOTHING;\n    END IF;\n    RETURN NULL;\nEND $function$",
    "CREATE OR REPLACE FUNCTION public.object_relations_kind()\n RETURNS trigger\n LANGUAGE plpgsql\nAS $function$\nDECLARE\n    lineage text;\nBEGIN\n    -- 종류를 한 번 읽는다 — 유효 기간의 사본과 계보의 원천 끝. 못 찾으면(지운 종류의 남은\n    -- 선) 둘 다 꺼진 것으로 친다.\n    SELECT CASE WHEN rt.effectivity THEN TRUE END, rt.lineage_source\n      INTO NEW.effectivity, lineage\n      FROM relation_types rt WHERE rt.slug = NEW.relation;\n    IF NEW.effectivity IS NULL\n       AND (NEW.valid_from IS NOT NULL OR NEW.valid_to IS NOT NULL) THEN\n        -- 메시지에 퍼센트 자리표를 쓰지 않는다 — 드라이버가 SQL 글의 그 글자를 자리표로\n        -- 읽는다(시험이 모델로 세울 때 `exec_driver_sql`).\n        RAISE EXCEPTION USING\n            MESSAGE = '관계 종류 ' || NEW.relation || '은(는) 유효 기간을 받지 않습니다',\n            ERRCODE = 'check_violation',\n            CONSTRAINT = 'ck_object_relations_period';\n    END IF;\n    -- 계보 선을 맺는 순간 — 원천의 지금 개정 값과 바뀐 때를 박는다(ADR 0041). 고정을 실어\n    -- 온 줄(묶음 · 되돌리기)은 그대로 둔다. 원천을 못 찾으면 비운 채로 둔다(FK 가 막는다).\n    IF TG_OP = 'INSERT' AND lineage IN ('src', 'dst') AND NEW.pinned_at IS NULL THEN\n        SELECT o.updated_at,\n               coalesce(NEW.pinned_revision, sp_revision(o.properties, t.revision_key))\n          INTO NEW.pinned_at, NEW.pinned_revision\n          FROM objects o JOIN object_types t ON t.id = o.type_id\n         WHERE o.id = CASE lineage WHEN 'src' THEN NEW.src_object_id\n                                   ELSE NEW.dst_object_id END;\n    END IF;\n    RETURN NEW;\nEND $function$",
    "CREATE OR REPLACE FUNCTION public.object_type_counts_delete()\n RETURNS trigger\n LANGUAGE plpgsql\nAS $function$\nBEGIN\n    INSERT INTO object_type_counts (type_id, delta)\n    SELECT type_id, -count(*) FROM counted_old WHERE deleted_at IS NULL GROUP BY type_id;\n    RETURN NULL;\nEND $function$",
    "CREATE OR REPLACE FUNCTION public.object_type_counts_insert()\n RETURNS trigger\n LANGUAGE plpgsql\nAS $function$\nBEGIN\n    INSERT INTO object_type_counts (type_id, delta)\n    SELECT type_id, count(*) FROM counted_new WHERE deleted_at IS NULL GROUP BY type_id;\n    RETURN NULL;\nEND $function$",
    "CREATE OR REPLACE FUNCTION public.object_type_counts_truncate()\n RETURNS trigger\n LANGUAGE plpgsql\nAS $function$\nBEGIN\n    DELETE FROM object_type_counts;\n    RETURN NULL;\nEND $function$",
    "CREATE OR REPLACE FUNCTION public.object_type_counts_update()\n RETURNS trigger\n LANGUAGE plpgsql\nAS $function$\nBEGIN\n    IF OLD.deleted_at IS NULL THEN\n        INSERT INTO object_type_counts (type_id, delta) VALUES (OLD.type_id, -1);\n    END IF;\n    IF NEW.deleted_at IS NULL THEN\n        INSERT INTO object_type_counts (type_id, delta) VALUES (NEW.type_id, 1);\n    END IF;\n    RETURN NULL;\nEND $function$",
    "CREATE OR REPLACE FUNCTION public.object_types_revision()\n RETURNS trigger\n LANGUAGE plpgsql\nAS $function$\nBEGIN\n    -- 이 타입의 객체를 원천으로 둔 계보 선 — 옛 칸으로 본 판정을 새 칸에서도 지킨다. 낡지\n    -- 않았던 선은 새 칸의 지금 값으로 박고, 낡았던 선은 새 칸에서도 낡게 둔다(새 칸의 값이\n    -- 비었으면 빈 글자를 박아 다름을 남긴다). 새 칸이 비면 바뀐 때로 판정한다.\n    UPDATE object_relations r SET\n        pinned_revision = CASE\n            WHEN NEW.revision_key = '' THEN NULL\n            WHEN NOT sp_lineage_stale(OLD.revision_key, o.properties, o.updated_at,\n                                      r.pinned_revision, r.pinned_at)\n                THEN sp_revision(o.properties, NEW.revision_key)\n            WHEN sp_revision(o.properties, NEW.revision_key) IS NULL THEN ''\n            ELSE NULL\n        END,\n        pinned_at = CASE\n            WHEN NEW.revision_key <> '' THEN r.pinned_at\n            WHEN NOT sp_lineage_stale(OLD.revision_key, o.properties, o.updated_at,\n                                      r.pinned_revision, r.pinned_at)\n                THEN greatest(r.pinned_at, o.updated_at)\n            ELSE least(r.pinned_at, o.updated_at - interval '1 microsecond')\n        END\n      FROM objects o, relation_types k\n     WHERE o.type_id = NEW.id AND k.lineage_source = 'src'\n       AND r.relation = k.slug AND r.src_object_id = o.id;\n    UPDATE object_relations r SET\n        pinned_revision = CASE\n            WHEN NEW.revision_key = '' THEN NULL\n            WHEN NOT sp_lineage_stale(OLD.revision_key, o.properties, o.updated_at,\n                                      r.pinned_revision, r.pinned_at)\n                THEN sp_revision(o.properties, NEW.revision_key)\n            WHEN sp_revision(o.properties, NEW.revision_key) IS NULL THEN ''\n            ELSE NULL\n        END,\n        pinned_at = CASE\n            WHEN NEW.revision_key <> '' THEN r.pinned_at\n            WHEN NOT sp_lineage_stale(OLD.revision_key, o.properties, o.updated_at,\n                                      r.pinned_revision, r.pinned_at)\n                THEN greatest(r.pinned_at, o.updated_at)\n            ELSE least(r.pinned_at, o.updated_at - interval '1 microsecond')\n        END\n      FROM objects o, relation_types k\n     WHERE o.type_id = NEW.id AND k.lineage_source = 'dst'\n       AND r.relation = k.slug AND r.dst_object_id = o.id;\n    RETURN NULL;\nEND $function$",
    "CREATE OR REPLACE FUNCTION public.relation_types_effectivity()\n RETURNS trigger\n LANGUAGE plpgsql\nAS $function$\nBEGIN\n    -- 값은 위 트리거가 종류에서 다시 읽는다 — 여기서는 그 트리거를 부르기만 한다.\n    UPDATE object_relations SET effectivity = CASE WHEN NEW.effectivity THEN TRUE END\n     WHERE relation = NEW.slug;\n    RETURN NULL;\nEND $function$",
    "CREATE OR REPLACE FUNCTION public.relation_types_lineage()\n RETURNS trigger\n LANGUAGE plpgsql\nAS $function$\nBEGIN\n    -- 원천 끝이 바뀌었다 — 계보가 아니게 됐으면 고정을 비우고, 끝이 정해지면 그 끝의 지금\n    -- 값으로 박는다(그때까지의 선은 그때 맺은 것으로 친다).\n    IF NEW.lineage_source = 'src' THEN\n        UPDATE object_relations r\n           SET pinned_at = o.updated_at,\n               pinned_revision = sp_revision(o.properties, t.revision_key)\n          FROM objects o JOIN object_types t ON t.id = o.type_id\n         WHERE r.relation = NEW.slug AND o.id = r.src_object_id;\n    ELSIF NEW.lineage_source = 'dst' THEN\n        UPDATE object_relations r\n           SET pinned_at = o.updated_at,\n               pinned_revision = sp_revision(o.properties, t.revision_key)\n          FROM objects o JOIN object_types t ON t.id = o.type_id\n         WHERE r.relation = NEW.slug AND o.id = r.dst_object_id;\n    ELSE\n        UPDATE object_relations SET pinned_at = NULL, pinned_revision = NULL\n         WHERE relation = NEW.slug AND (pinned_at IS NOT NULL OR pinned_revision IS NOT NULL);\n    END IF;\n    RETURN NULL;\nEND $function$",
    "CREATE OR REPLACE FUNCTION public.sp_bigrams(t text)\n RETURNS text[]\n LANGUAGE sql\n IMMUTABLE PARALLEL SAFE STRICT\nAS $function$\n  SELECT coalesce(array_agg(DISTINCT substr(lower(t), i, 2)), '{}'::text[])\n  FROM generate_series(1, char_length(t) - 1) AS i\n$function$",
    "CREATE OR REPLACE FUNCTION public.sp_date(raw text)\n RETURNS date\n LANGUAGE plpgsql\n IMMUTABLE PARALLEL SAFE STRICT\nAS $function$\nDECLARE\n  d text := substr(translate(substr(raw, 1, 10), '-', ''), 1, 8);\n  y int;\n  m int;\n  dd int;\nBEGIN\n  IF length(d) <> 8 OR translate(d, '0123456789', '') <> '' THEN\n    RETURN NULL;\n  END IF;\n  y := substr(d, 1, 4)::int;\n  m := substr(d, 5, 2)::int;\n  dd := substr(d, 7, 2)::int;\n  IF y < 1 OR m < 1 OR m > 12 OR dd < 1 OR dd > (\n    CASE\n      WHEN m = 2 THEN\n        CASE WHEN (mod(y, 4) = 0 AND mod(y, 100) <> 0) OR mod(y, 400) = 0 THEN 29 ELSE 28 END\n      WHEN m IN (4, 6, 9, 11) THEN 30\n      ELSE 31\n    END\n  ) THEN\n    RETURN NULL;\n  END IF;\n  RETURN make_date(y, m, dd);\nEND\n$function$",
    "CREATE OR REPLACE FUNCTION public.sp_job_brief(r jsonb)\n RETURNS jsonb\n LANGUAGE plpgsql\n IMMUTABLE PARALLEL SAFE\nAS $function$\nDECLARE\n  out jsonb;\n  k text;\n  v jsonb;\n  n jsonb;\nBEGIN\n  IF r IS NULL THEN\n    RETURN NULL;\n  END IF;\n  IF jsonb_typeof(r) = 'object' THEN\n    -- 줄 수는 jsonpath 로 센다 — `r -> 'rows'` 로 꺼내면 수십 MB 배열을 통째로 베낀다\n    -- (50건에 0.24초 → 0.04초, 2026-10-09 실측). 줄 목록을 뺀 나머지만 훑는다.\n    -- strict 라야 배열을 낱개로 풀지 않는다(lax 는 `rows` 의 줄마다 걸러 못 알아본다).\n    n := jsonb_path_query_first(r, 'strict $.rows ? (@.type() == \"array\").size()', '{}', true);\n    out := '{}'::jsonb;\n    FOR k, v IN SELECT * FROM jsonb_each(CASE WHEN n IS NULL THEN r ELSE r - 'rows' END) LOOP\n      out := out || jsonb_build_object(k, sp_job_brief(v));\n    END LOOP;\n    IF n IS NOT NULL THEN\n      out := out || jsonb_build_object('rows', '[]'::jsonb, 'rows_omitted', n);\n    END IF;\n    RETURN out;\n  END IF;\n  -- 배열은 안에 객체가 있을 때만 들어간다(묶음의 `objects[].plan.rows`) — 글자 목록\n  -- (`errors` 등)을 한 칸씩 부르면 그것만으로 느려진다.\n  IF jsonb_typeof(r) = 'array' AND jsonb_typeof(r -> 0) IN ('object', 'array') THEN\n    SELECT coalesce(jsonb_agg(sp_job_brief(e) ORDER BY i), '[]'::jsonb)\n      INTO out FROM jsonb_array_elements(r) WITH ORDINALITY AS t(e, i);\n    RETURN out;\n  END IF;\n  RETURN r;\nEND\n$function$",
    "CREATE OR REPLACE FUNCTION public.sp_revision(properties jsonb, key text)\n RETURNS text\n LANGUAGE sql\n IMMUTABLE PARALLEL SAFE\nAS $function$\n    SELECT CASE WHEN key <> '' THEN properties ->> key END\n$function$",
    "CREATE OR REPLACE FUNCTION public.sp_lineage_stale(key text, properties jsonb, updated_at timestamp with time zone, pinned_revision text, pinned_at timestamp with time zone)\n RETURNS boolean\n LANGUAGE sql\n IMMUTABLE PARALLEL SAFE\nAS $function$\n    SELECT CASE\n        WHEN key <> '' THEN sp_revision(properties, key) IS DISTINCT FROM pinned_revision\n        ELSE coalesce(updated_at > pinned_at, false)\n    END\n$function$",
    "CREATE OR REPLACE FUNCTION public.sp_map_hash(id uuid)\n RETURNS bigint\n LANGUAGE sql\n IMMUTABLE PARALLEL SAFE STRICT\nAS $function$\n  SELECT ('x' || substr(md5(id::text), 1, 16))::bit(64)::bigint\n$function$",
)

#: 트리거(`pg_get_triggerdef`) — 표 뒤에.
TRIGGERS: tuple[str, ...] = (
    "CREATE TRIGGER object_relations_kind BEFORE INSERT OR UPDATE OF relation, valid_from, valid_to, effectivity ON public.object_relations FOR EACH ROW EXECUTE FUNCTION object_relations_kind()",
    "CREATE TRIGGER object_types_revision AFTER UPDATE OF revision_key ON public.object_types FOR EACH ROW WHEN (((old.revision_key)::text IS DISTINCT FROM (new.revision_key)::text)) EXECUTE FUNCTION object_types_revision()",
    "CREATE TRIGGER attachments_follow_object AFTER UPDATE OF owner_workspace_id ON public.objects FOR EACH ROW WHEN ((old.owner_workspace_id IS DISTINCT FROM new.owner_workspace_id)) EXECUTE FUNCTION attachments_follow_object()",
    "CREATE TRIGGER object_refs_on_insert AFTER INSERT ON public.objects REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION object_refs_inserted()",
    "CREATE TRIGGER object_refs_on_update AFTER UPDATE ON public.objects REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION object_refs_updated()",
    "CREATE TRIGGER object_type_counts_delete AFTER DELETE ON public.objects REFERENCING OLD TABLE AS counted_old FOR EACH STATEMENT EXECUTE FUNCTION object_type_counts_delete()",
    "CREATE TRIGGER object_type_counts_insert AFTER INSERT ON public.objects REFERENCING NEW TABLE AS counted_new FOR EACH STATEMENT EXECUTE FUNCTION object_type_counts_insert()",
    "CREATE TRIGGER object_type_counts_truncate AFTER TRUNCATE ON public.objects FOR EACH STATEMENT EXECUTE FUNCTION object_type_counts_truncate()",
    "CREATE TRIGGER object_type_counts_update AFTER UPDATE OF type_id, deleted_at ON public.objects FOR EACH ROW WHEN (((old.type_id IS DISTINCT FROM new.type_id) OR ((old.deleted_at IS NULL) IS DISTINCT FROM (new.deleted_at IS NULL)))) EXECUTE FUNCTION object_type_counts_update()",
    "CREATE TRIGGER object_refs_on_redefine AFTER INSERT OR DELETE OR UPDATE ON public.property_defs FOR EACH ROW EXECUTE FUNCTION object_refs_redefined()",
    "CREATE TRIGGER relation_types_effectivity AFTER UPDATE OF effectivity ON public.relation_types FOR EACH ROW WHEN ((old.effectivity IS DISTINCT FROM new.effectivity)) EXECUTE FUNCTION relation_types_effectivity()",
    "CREATE TRIGGER relation_types_lineage AFTER UPDATE OF lineage_source ON public.relation_types FOR EACH ROW WHEN (((old.lineage_source)::text IS DISTINCT FROM (new.lineage_source)::text)) EXECUTE FUNCTION relation_types_lineage()",
    "CREATE TRIGGER relation_types_lineage_new AFTER INSERT ON public.relation_types FOR EACH ROW WHEN (((new.lineage_source)::text <> ''::text)) EXECUTE FUNCTION relation_types_lineage()",
)

#: 확장 통계(`pg_get_statisticsobjdef`) — 큰 참조 색인의 계획을 바로잡는다(SP 0062).
STATISTICS: tuple[str, ...] = (
    "CREATE STATISTICS public.st_object_refs_dst_key (ndistinct, dependencies) ON key, dst_id FROM object_refs",
    "CREATE STATISTICS public.st_object_refs_type_key (ndistinct, dependencies) ON key, src_type_id FROM object_refs",
)

#: 내릴 때 지울 함수(표는 트리거를 데리고 사라진다).
FUNCTION_NAMES: tuple[str, ...] = (
    "attachments_follow_object()",
    "object_refs_inserted()",
    "object_refs_redefined()",
    "object_refs_updated()",
    "object_relations_kind()",
    "object_type_counts_delete()",
    "object_type_counts_insert()",
    "object_type_counts_truncate()",
    "object_type_counts_update()",
    "object_types_revision()",
    "relation_types_effectivity()",
    "relation_types_lineage()",
    "sp_bigrams(t text)",
    "sp_date(raw text)",
    "sp_job_brief(r jsonb)",
    "sp_lineage_stale(key text, properties jsonb, updated_at timestamp with time zone, pinned_revision text, pinned_at timestamp with time zone)",
    "sp_map_hash(id uuid)",
    "sp_revision(properties jsonb, key text)",
)


def upgrade() -> None:
    bind = op.get_bind()
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    _ensure_vector()
    for ddl in FUNCTIONS:
        bind.exec_driver_sql(ddl)
    op.create_table(
        "cut_questions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("method", sa.String(length=10), nullable=False),
        sa.Column("route", sa.String(length=300), nullable=False),
        sa.Column(
            "shape",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("request_id", sa.String(length=40), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cut_questions")),
    )
    op.create_index(
        op.f("ix_cut_questions_created_at"), "cut_questions", ["created_at"], unique=False
    )
    op.create_table(
        "extension_states",
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_extension_states")),
    )
    op.create_table(
        "graph_calc_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("engine", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("stats", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_graph_calc_runs")),
    )
    op.create_table(
        "graph_edge_snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("counted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("seconds", sa.Float(), nullable=False),
        sa.Column("relations", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("refs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("links", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_graph_edge_snapshots")),
    )
    op.create_table(
        "graph_map_counted",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("counted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("seconds", sa.Float(), nullable=False),
        sa.Column("layout_id", sa.Integer(), nullable=False),
        sa.Column("points_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("points_keys", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_graph_map_counted")),
    )
    op.create_table(
        "graph_map_counts",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("hub_id", sa.UUID(), nullable=True),
        sa.Column("type_id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=True),
        sa.Column("n", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_graph_map_counts")),
    )
    op.create_table(
        "graph_map_frozen",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("hub_id", sa.UUID(), nullable=True),
        sa.Column("type_id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=True),
        sa.Column("n", sa.BigInteger(), nullable=False),
        sa.Column("layout_id", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_graph_map_frozen")),
    )
    op.create_index("ix_graph_map_frozen_hub", "graph_map_frozen", ["hub_id"], unique=False)
    op.create_table(
        "graph_map_layouts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("base_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("scale", sa.Float(), nullable=False),
        sa.Column("bbox", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("hub_keys", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("slots", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("stats", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_graph_map_layouts")),
    )
    op.create_table(
        "graph_map_links",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("a_id", sa.UUID(), nullable=False),
        sa.Column("b_id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=True),
        sa.Column("n", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_graph_map_links")),
    )
    op.create_index("ix_graph_map_links_a", "graph_map_links", ["a_id"], unique=False)
    op.create_index("ix_graph_map_links_b", "graph_map_links", ["b_id"], unique=False)
    op.create_table(
        "graph_map_masters",
        sa.Column("object_id", sa.UUID(), nullable=False),
        sa.Column("type_id", sa.UUID(), nullable=False),
        sa.Column("x", sa.Float(), nullable=False),
        sa.Column("y", sa.Float(), nullable=False),
        sa.Column("placed_in", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("object_id", name=op.f("pk_graph_map_masters")),
    )
    op.create_table(
        "graph_map_points",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("hub_id", sa.UUID(), nullable=False),
        sa.Column("h", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_graph_map_points")),
    )
    op.create_index(
        "ix_graph_map_points_hub",
        "graph_map_points",
        ["hub_id", "h"],
        unique=False,
        postgresql_include=["id"],
    )
    op.create_table(
        "job_files",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=120), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=True),
        sa.Column("path", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(data IS NULL) <> (path IS NULL)", name=op.f("ck_job_files_one_place")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_files")),
    )
    op.create_index(op.f("ix_job_files_expires_at"), "job_files", ["expires_at"], unique=False)
    op.create_index(op.f("ix_job_files_sha256"), "job_files", ["sha256"], unique=False)
    op.create_table(
        "nav_groups",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("slug", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.Column("icon", sa.String(length=40), server_default="", nullable=False),
        sa.Column("audience", sa.String(length=20), server_default="everyone", nullable=False),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("color", sa.String(length=7), server_default="", nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["nav_groups.id"],
            name=op.f("fk_nav_groups_parent_id_nav_groups"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_nav_groups")),
        sa.UniqueConstraint("slug", name="uq_nav_groups_slug"),
    )
    op.create_index(op.f("ix_nav_groups_parent_id"), "nav_groups", ["parent_id"], unique=False)
    op.create_table(
        "object_interfaces",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("slug", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.Column("icon", sa.String(length=40), server_default="", nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "extends_slugs",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "list_view",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("managed_by", sa.String(length=40), server_default="", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_object_interfaces")),
        sa.UniqueConstraint("slug", name="uq_object_interfaces_slug"),
    )
    op.create_table(
        "object_relation_tombstones",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("src_object_id", sa.UUID(), nullable=False),
        sa.Column("dst_object_id", sa.UUID(), nullable=False),
        sa.Column("relation", sa.String(length=32), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column(
            "removed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_object_relation_tombstones")),
    )
    op.create_index(
        op.f("ix_object_relation_tombstones_relation"),
        "object_relation_tombstones",
        ["relation"],
        unique=False,
    )
    op.create_index(
        op.f("ix_object_relation_tombstones_src_object_id"),
        "object_relation_tombstones",
        ["src_object_id"],
        unique=False,
    )
    op.create_index(
        "ix_relation_tombstones_removed",
        "object_relation_tombstones",
        ["removed_at"],
        unique=False,
    )
    op.create_table(
        "object_type_counts",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("type_id", sa.UUID(), nullable=False),
        sa.Column("delta", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_object_type_counts")),
    )
    op.create_table(
        "property_defs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("owner_kind", sa.String(length=20), server_default="type", nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("key", sa.String(length=48), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.Column("data_type", sa.String(length=20), nullable=False),
        sa.Column("unit", sa.String(length=24), server_default="", nullable=False),
        sa.Column("help", sa.String(length=200), server_default="", nullable=False),
        sa.Column("required", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("multi", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("enum_options", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("ref_type_slug", sa.String(length=32), nullable=True),
        sa.Column("inverse_label", sa.String(length=64), server_default="", nullable=False),
        sa.Column("min_value", sa.Float(), nullable=True),
        sa.Column("max_value", sa.Float(), nullable=True),
        sa.Column("decimals", sa.Integer(), nullable=True),
        sa.Column("pattern", sa.String(length=200), nullable=True),
        sa.Column("accept", sa.String(length=16), nullable=True),
        sa.Column("default_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("unique", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("section", sa.String(length=48), server_default="", nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_property_defs")),
        sa.UniqueConstraint(
            "owner_kind", "owner_id", "key", name="uq_property_defs_owner_key"
        ),
    )
    op.create_index(
        op.f("ix_property_defs_owner_id"), "property_defs", ["owner_id"], unique=False
    )
    op.create_table(
        "relation_types",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("slug", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.Column("inverse_label", sa.String(length=64), server_default="", nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("directed", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("transitive", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("acyclic", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "cardinality", sa.String(length=20), server_default="many_to_many", nullable=False
        ),
        sa.Column("effectivity", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("quantity_key", sa.String(length=48), server_default="", nullable=False),
        sa.Column("lineage_source", sa.String(length=8), server_default="", nullable=False),
        sa.Column("src_type_slugs", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("dst_type_slugs", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("managed_by", sa.String(length=40), server_default="", nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_relation_types")),
        sa.UniqueConstraint("slug", name="uq_relation_types_slug"),
    )
    op.create_table(
        "request_timings",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("method", sa.String(length=10), nullable=False),
        sa.Column("route", sa.String(length=300, collation="C"), nullable=False),
        sa.Column("path", sa.String(length=300), nullable=False),
        sa.Column("status_code", sa.SmallInteger(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("response_bytes", sa.BigInteger(), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=True),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("request_id", sa.String(length=40), nullable=True),
        sa.Column("tool", sa.String(length=64), nullable=True),
        sa.Column("tool_call", sa.String(length=24), nullable=True),
        sa.Column("empty", sa.Boolean(), nullable=True),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_request_timings")),
    )
    op.create_index(
        op.f("ix_request_timings_created_at"), "request_timings", ["created_at"], unique=False
    )
    op.create_index(
        "ix_request_timings_route",
        "request_timings",
        ["route", "method", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_request_timings_tool",
        "request_timings",
        ["tool", "created_at"],
        unique=False,
        postgresql_where=sa.text("tool IS NOT NULL"),
    )
    op.create_table(
        "worker_heartbeats",
        sa.Column("worker_id", sa.String(length=80), nullable=False),
        sa.Column("host", sa.String(length=120), nullable=False),
        sa.Column("pid", sa.Integer(), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("current_job_id", sa.UUID(), nullable=True),
        sa.PrimaryKeyConstraint("worker_id", name=op.f("pk_worker_heartbeats")),
    )
    op.create_table(
        "graph_calc_clusters",
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("cluster", sa.Integer(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("representative_id", sa.UUID(), nullable=False),
        sa.Column("label", sa.String(length=300), nullable=False),
        sa.Column("types", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["graph_calc_runs.id"],
            name=op.f("fk_graph_calc_clusters_run_id_graph_calc_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id", "cluster", name=op.f("pk_graph_calc_clusters")),
    )
    op.create_table(
        "graph_calc_scores",
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("metric", sa.String(length=24), nullable=False),
        sa.Column("relation", sa.String(length=64), nullable=False),
        sa.Column("object_id", sa.UUID(), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["graph_calc_runs.id"],
            name=op.f("fk_graph_calc_scores_run_id_graph_calc_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "run_id", "metric", "relation", "object_id", name=op.f("pk_graph_calc_scores")
        ),
    )
    op.create_index(
        "ix_graph_calc_scores_object", "graph_calc_scores", ["object_id"], unique=False
    )
    op.create_index(
        "ix_graph_calc_scores_rank",
        "graph_calc_scores",
        ["run_id", "metric", "relation", "rank"],
        unique=False,
    )
    op.create_index(
        "ix_graph_calc_scores_value",
        "graph_calc_scores",
        ["run_id", "metric", "relation", "value"],
        unique=False,
    )
    op.create_table(
        "graph_calc_similar",
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("relation", sa.String(length=64), nullable=False),
        sa.Column("object_id", sa.UUID(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("other_id", sa.UUID(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["graph_calc_runs.id"],
            name=op.f("fk_graph_calc_similar_run_id_graph_calc_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "run_id", "relation", "object_id", "rank", name=op.f("pk_graph_calc_similar")
        ),
    )
    op.create_index(
        "ix_graph_calc_similar_object", "graph_calc_similar", ["object_id"], unique=False
    )
    op.create_table(
        "object_types",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("slug", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.Column("icon", sa.String(length=40), server_default="", nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("nav_group_id", sa.UUID(), nullable=True),
        sa.Column("kind_class", sa.String(length=20), server_default="record", nullable=False),
        sa.Column("system_source", sa.String(length=40), server_default="", nullable=False),
        sa.Column("entry_policy", sa.String(length=20), server_default="open", nullable=False),
        sa.Column(
            "interface_slugs",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("core", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("managed_by", sa.String(length=40), server_default="", nullable=False),
        sa.Column("key_policy", sa.String(length=20), server_default="none", nullable=False),
        sa.Column("key_scope", sa.String(length=20), server_default="global", nullable=False),
        sa.Column(
            "temporal_kind", sa.String(length=20), server_default="evergreen", nullable=False
        ),
        sa.Column("usage", sa.String(length=16), server_default="axis", nullable=False),
        sa.Column("revision_key", sa.String(length=48), server_default="", nullable=False),
        sa.Column("scope", sa.String(length=40), server_default="", nullable=False),
        sa.Column(
            "list_view",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "form_view",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "detail_view",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("title_template", sa.String(length=200), server_default="", nullable=False),
        sa.Column("label_prefix", sa.String(length=80), server_default="", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["nav_group_id"],
            ["nav_groups.id"],
            name=op.f("fk_object_types_nav_group_id_nav_groups"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_object_types")),
        sa.UniqueConstraint("slug", name="uq_object_types_slug"),
    )
    op.create_table(
        "board_posts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("author_id", sa.UUID(), nullable=True),
        sa.Column("author_name", sa.String(length=100), nullable=False),
        sa.Column("pinned", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["users.id"],
            name=op.f("fk_board_posts_author_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["deleted_by_id"],
            ["users.id"],
            name=op.f("fk_board_posts_deleted_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_board_posts")),
    )
    op.create_index(
        op.f("ix_board_posts_created_at"), "board_posts", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_board_posts_deleted_at"), "board_posts", ["deleted_at"], unique=False
    )
    op.create_table(
        "bundle_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("actor_id", sa.UUID(), nullable=True),
        sa.Column("actor_label", sa.String(length=200), nullable=False),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.Column("label", sa.String(length=300), nullable=False),
        sa.Column(
            "origin",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("counts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("undone_by_id", sa.UUID(), nullable=True),
        sa.Column("undo_note", sa.String(length=500), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_bundle_runs_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["undone_by_id"],
            ["users.id"],
            name=op.f("fk_bundle_runs_undone_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bundle_runs")),
    )
    op.create_index("ix_bundle_runs_at", "bundle_runs", ["at"], unique=False)
    op.create_table(
        "core_subscriptions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("base_url", sa.String(length=500), nullable=False),
        sa.Column("system", sa.String(length=100), server_default="", nullable=False),
        sa.Column(
            "auth",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("source_name", sa.String(length=40), nullable=False),
        sa.Column(
            "groups",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("interval_minutes", sa.Integer(), server_default="60", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("definitions_mark", sa.String(length=64), server_default="", nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=20), nullable=True),
        sa.Column("last_error", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "held",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "state",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_core_subscriptions_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_core_subscriptions")),
        sa.UniqueConstraint("base_url", name=op.f("uq_core_subscriptions_base_url")),
    )
    op.create_table(
        "graph_map_hub_keys",
        sa.Column("type_id", sa.UUID(), nullable=False),
        sa.Column("key", sa.String(length=48), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(
            ["type_id"],
            ["object_types.id"],
            name=op.f("fk_graph_map_hub_keys_type_id_object_types"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("type_id", name=op.f("pk_graph_map_hub_keys")),
    )
    op.create_table(
        "jobs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column(
            "params",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("input_file_id", sa.UUID(), nullable=True),
        sa.Column("output_file_id", sa.UUID(), nullable=True),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column(
            "progress",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("requested_by_id", sa.UUID(), nullable=True),
        sa.Column("workspace_id", sa.UUID(), nullable=True),
        sa.Column("worker_id", sa.String(length=80), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["input_file_id"],
            ["job_files.id"],
            name=op.f("fk_jobs_input_file_id_job_files"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["output_file_id"],
            ["job_files.id"],
            name=op.f("fk_jobs_output_file_id_job_files"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["jobs.id"],
            name=op.f("fk_jobs_parent_id_jobs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by_id"],
            ["users.id"],
            name=op.f("fk_jobs_requested_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_jobs_workspace_id_workspaces"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
    )
    op.create_index(op.f("ix_jobs_created_at"), "jobs", ["created_at"], unique=False)
    op.create_index(op.f("ix_jobs_kind"), "jobs", ["kind"], unique=False)
    op.create_index(op.f("ix_jobs_status"), "jobs", ["status"], unique=False)
    op.create_index(op.f("ix_jobs_workspace_id"), "jobs", ["workspace_id"], unique=False)
    op.create_table(
        "metric_defs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("slug", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("source_type_id", sa.UUID(), nullable=False),
        sa.Column(
            "spec",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("interval_hours", sa.Integer(), server_default="24", nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("overlap", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("current_run_id", sa.UUID(), nullable=True),
        sa.Column("cells_run_id", sa.UUID(), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=20), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("cells", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("insights_off", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("insights_scanned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "insights_owners",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_metric_defs_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_type_id"],
            ["object_types.id"],
            name=op.f("fk_metric_defs_source_type_id_object_types"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_metric_defs")),
        sa.UniqueConstraint("slug", name=op.f("uq_metric_defs_slug")),
    )
    op.create_index(
        op.f("ix_metric_defs_source_type_id"), "metric_defs", ["source_type_id"], unique=False
    )
    op.create_table(
        "object_links",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("src_type", sa.String(length=32), nullable=False),
        sa.Column("src_id", sa.UUID(), nullable=False),
        sa.Column("dst_type", sa.String(length=32), nullable=False),
        sa.Column("dst_id", sa.UUID(), nullable=False),
        sa.Column("relation", sa.String(length=32), nullable=False),
        sa.Column(
            "properties",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("evidence_note", sa.String(length=500), server_default="", nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_object_links_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_object_links")),
        sa.UniqueConstraint("src_id", "dst_id", "relation", name="uq_object_links_edge"),
    )
    op.create_index(
        "ix_object_links_dst", "object_links", ["dst_id", "relation"], unique=False
    )
    op.create_index(
        op.f("ix_object_links_relation"), "object_links", ["relation"], unique=False
    )
    op.create_index(
        "ix_object_links_src", "object_links", ["src_id", "relation"], unique=False
    )
    op.create_table(
        "objects",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("type_id", sa.UUID(), nullable=False),
        sa.Column("key", sa.String(length=120), nullable=True),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "properties",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("owner_workspace_id", sa.UUID(), nullable=True),
        sa.Column("valid_from_year", sa.Integer(), nullable=True),
        sa.Column("valid_to_year", sa.Integer(), nullable=True),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "human_edits",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "previous_keys",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("merged_into_id", sa.UUID(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_objects_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["merged_into_id"],
            ["objects.id"],
            name=op.f("fk_objects_merged_into_id_objects"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["owner_workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_objects_owner_workspace_id_workspaces"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["type_id"],
            ["object_types.id"],
            name=op.f("fk_objects_type_id_object_types"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_objects")),
    )
    op.create_index(op.f("ix_objects_deleted_at"), "objects", ["deleted_at"], unique=False)
    op.create_index(
        "ix_objects_key_bigram",
        "objects",
        [sa.literal_column("sp_bigrams(key)")],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_objects_key_trgm",
        "objects",
        ["key"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"key": "gin_trgm_ops"},
    )
    op.create_index("ix_objects_key_type", "objects", ["key", "type_id"], unique=False)
    op.create_index(op.f("ix_objects_label"), "objects", ["label"], unique=False)
    op.create_index(
        "ix_objects_label_bigram",
        "objects",
        [sa.literal_column("sp_bigrams(label)")],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_objects_label_trgm",
        "objects",
        ["label"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"label": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_objects_merged_into",
        "objects",
        ["merged_into_id"],
        unique=False,
        postgresql_where=sa.text("merged_into_id IS NOT NULL"),
    )
    op.create_index(
        op.f("ix_objects_owner_workspace_id"), "objects", ["owner_workspace_id"], unique=False
    )
    op.create_index(op.f("ix_objects_type_id"), "objects", ["type_id"], unique=False)
    op.create_index(
        "ix_objects_type_key_norm",
        "objects",
        [
            "type_id",
            sa.literal_column(
                "lower(normalize(regexp_replace(btrim(key), '\\s+', ' ', 'g'), NFKC))"
            ),
        ],
        unique=False,
        postgresql_where=sa.text("key IS NOT NULL"),
    )
    op.create_index(
        "ix_objects_type_label_lower",
        "objects",
        ["type_id", sa.literal_column("lower(label)")],
        unique=False,
    )
    op.create_index("ix_objects_type_status", "objects", ["type_id", "status"], unique=False)
    op.create_index(
        "ix_objects_type_updated", "objects", ["type_id", "updated_at"], unique=False
    )
    op.create_table(
        "ontology_snapshots",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "taken_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("actor_id", sa.UUID(), nullable=True),
        sa.Column("actor_label", sa.String(length=120), server_default="", nullable=False),
        sa.Column("reason", sa.String(length=200), server_default="", nullable=False),
        sa.Column(
            "schema",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_ontology_snapshots_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ontology_snapshots")),
    )
    op.create_index(
        op.f("ix_ontology_snapshots_taken_at"),
        "ontology_snapshots",
        ["taken_at"],
        unique=False,
    )
    # 정의 제안(SP 0107, ADR 0096) — v0.4.111 따라잡기에서 접었다. 스냅숏을 가리키므로 그 뒤에.
    op.create_table(
        "ontology_proposals",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="proposed", nullable=False),
        sa.Column(
            "schema",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("source", sa.String(length=40), server_default="", nullable=False),
        sa.Column(
            "plan",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("fingerprint", sa.String(length=64), server_default="", nullable=False),
        sa.Column(
            "planned_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("summary", sa.String(length=300), server_default="", nullable=False),
        sa.Column("note", sa.Text(), server_default="", nullable=False),
        sa.Column("origin_ref", sa.String(length=300), server_default="", nullable=False),
        sa.Column("tool", sa.String(length=64), server_default="", nullable=False),
        sa.Column("token_name", sa.String(length=120), server_default="", nullable=False),
        sa.Column("proposed_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("decided_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.String(length=500), server_default="", nullable=False),
        sa.Column("snapshot_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('proposed', 'accepted', 'rejected', 'withdrawn')",
            name=op.f("ck_ontology_proposals_status"),
        ),
        sa.ForeignKeyConstraint(
            ["decided_by_id"],
            ["users.id"],
            name=op.f("fk_ontology_proposals_decided_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["proposed_by_id"],
            ["users.id"],
            name=op.f("fk_ontology_proposals_proposed_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["ontology_snapshots.id"],
            name=op.f("fk_ontology_proposals_snapshot_id_ontology_snapshots"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ontology_proposals")),
    )
    op.create_index(
        "ix_ontology_proposals_by",
        "ontology_proposals",
        ["proposed_by_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_ontology_proposals_open",
        "ontology_proposals",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'proposed'"),
    )
    op.create_table(
        "platform_profile",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("summary", sa.String(length=300), server_default="", nullable=False),
        sa.Column("notes", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "facts_seen",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(
            ["updated_by_id"],
            ["users.id"],
            name=op.f("fk_platform_profile_updated_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_profile")),
    )
    op.create_table(
        "review_auto_rules",
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("threshold", sa.Float(), server_default="0.95", nullable=False),
        sa.Column("enabled_by_id", sa.UUID(), nullable=True),
        sa.Column("enabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_job_id", sa.UUID(), nullable=True),
        sa.Column("last_note", sa.String(length=500), server_default="", nullable=False),
        sa.ForeignKeyConstraint(
            ["enabled_by_id"],
            ["users.id"],
            name=op.f("fk_review_auto_rules_enabled_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("kind", name=op.f("pk_review_auto_rules")),
    )
    op.create_table(
        "review_decisions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("batch_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("item_id", sa.String(length=300), nullable=False),
        sa.Column("question", sa.String(length=500), server_default="", nullable=False),
        sa.Column("action", sa.String(length=12), nullable=False),
        sa.Column("choice", sa.String(length=200), server_default="", nullable=False),
        sa.Column("choice_label", sa.String(length=300), server_default="", nullable=False),
        sa.Column("recommended", sa.String(length=200), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("followed", sa.Boolean(), nullable=True),
        sa.Column("mode", sa.String(length=12), server_default="one", nullable=False),
        sa.Column("threshold", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("message", sa.String(length=500), server_default="", nullable=False),
        sa.Column("rows", sa.Integer(), server_default="0", nullable=False),
        sa.Column("signature", sa.String(length=64), server_default="", nullable=False),
        sa.Column(
            "undo",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("undoable", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("type_slug", sa.String(length=64), server_default="", nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=True),
        sa.Column("decided_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "decided_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("undone_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(
            ["decided_by_id"],
            ["users.id"],
            name=op.f("fk_review_decisions_decided_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["undone_by_id"],
            ["users.id"],
            name=op.f("fk_review_decisions_undone_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_review_decisions_workspace_id_workspaces"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_review_decisions")),
    )
    op.create_index(
        "ix_review_decisions_batch", "review_decisions", ["batch_id"], unique=False
    )
    op.create_index(
        "ix_review_decisions_item", "review_decisions", ["kind", "item_id"], unique=False
    )
    op.create_index(
        "ix_review_decisions_kind_at", "review_decisions", ["kind", "decided_at"], unique=False
    )
    op.create_table(
        "saved_views",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("type_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("owner_user_id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=True),
        sa.Column(
            "query",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "summary",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("home_order", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name=op.f("fk_saved_views_owner_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["type_id"],
            ["object_types.id"],
            name=op.f("fk_saved_views_type_id_object_types"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_saved_views_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_saved_views")),
    )
    op.create_index(
        op.f("ix_saved_views_home_order"), "saved_views", ["home_order"], unique=False
    )
    op.create_index(op.f("ix_saved_views_type_id"), "saved_views", ["type_id"], unique=False)
    op.create_index(
        "ix_saved_views_type_owner", "saved_views", ["type_id", "owner_user_id"], unique=False
    )
    op.create_index(
        op.f("ix_saved_views_workspace_id"), "saved_views", ["workspace_id"], unique=False
    )
    op.create_table(
        "semantic_targets",
        sa.Column("type_id", sa.UUID(), nullable=False),
        sa.Column("fields", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_semantic_targets_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["type_id"],
            ["object_types.id"],
            name=op.f("fk_semantic_targets_type_id_object_types"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("type_id", name=op.f("pk_semantic_targets")),
    )
    op.create_table(
        "slide_templates",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("subject_type_id", sa.UUID(), nullable=False),
        sa.Column("rows", sa.Integer(), nullable=False),
        sa.Column("cols", sa.Integer(), nullable=False),
        sa.Column(
            "areas",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_slide_templates_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["subject_type_id"],
            ["object_types.id"],
            name=op.f("fk_slide_templates_subject_type_id_object_types"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_slide_templates")),
        sa.UniqueConstraint("name", name=op.f("uq_slide_templates_name")),
    )
    op.create_index(
        op.f("ix_slide_templates_subject_type_id"),
        "slide_templates",
        ["subject_type_id"],
        unique=False,
    )
    op.create_table(
        "webhooks",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=False),
        sa.Column("secret", sa.String(length=200), server_default="", nullable=False),
        sa.Column(
            "events",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("type_slugs", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("core_types_only", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("last_status", sa.String(length=20), nullable=True),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_webhooks_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_webhooks")),
    )
    op.create_table(
        "attachment_tickets",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("token_name", sa.String(length=100), nullable=True),
        sa.Column("owner_table", sa.String(length=60), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("owner_field", sa.String(length=48), nullable=True),
        sa.Column("filename", sa.String(length=255), server_default="", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attachment_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["attachment_id"],
            ["attachments.id"],
            name=op.f("fk_attachment_tickets_attachment_id_attachments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_attachment_tickets_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_attachment_tickets")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_attachment_tickets_token_hash")),
    )
    op.create_index(
        op.f("ix_attachment_tickets_user_id"), "attachment_tickets", ["user_id"], unique=False
    )
    op.create_table(
        "board_comments",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("post_id", sa.UUID(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("author_id", sa.UUID(), nullable=True),
        sa.Column("author_name", sa.String(length=100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["users.id"],
            name=op.f("fk_board_comments_author_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["deleted_by_id"],
            ["users.id"],
            name=op.f("fk_board_comments_deleted_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["post_id"],
            ["board_posts.id"],
            name=op.f("fk_board_comments_post_id_board_posts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_board_comments")),
    )
    op.create_index(
        op.f("ix_board_comments_post_id"), "board_comments", ["post_id"], unique=False
    )
    op.create_table(
        "bundle_undo_entries",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("table_name", sa.String(length=64), nullable=False),
        sa.Column("target_id", sa.UUID(), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("after", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("label", sa.String(length=300), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["bundle_runs.id"],
            name=op.f("fk_bundle_undo_entries_run_id_bundle_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bundle_undo_entries")),
    )
    op.create_index(
        "ix_bundle_undo_entries_run", "bundle_undo_entries", ["run_id", "seq"], unique=False
    )
    op.create_table(
        "data_sources",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("slug", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("kind", sa.String(length=20), server_default="odata", nullable=False),
        sa.Column("base_url", sa.String(length=500), server_default="", nullable=False),
        sa.Column("entity_set", sa.String(length=500), nullable=False),
        sa.Column(
            "options",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("filter", sa.Text(), server_default="", nullable=False),
        sa.Column("select", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "auth",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("page_size", sa.Integer(), server_default="500", nullable=False),
        sa.Column("type_id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=True),
        sa.Column(
            "mapping",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("since_mark", sa.String(length=64), server_default="", nullable=False),
        sa.Column(
            "relations_since_mark", sa.String(length=64), server_default="", nullable=False
        ),
        sa.Column(
            "relations_waiting",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("reconciled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_name", sa.String(length=100), server_default="", nullable=False),
        sa.Column("deprecate_missing", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("interval_minutes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("subscription_id", sa.UUID(), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=20), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_data_sources_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["core_subscriptions.id"],
            name=op.f("fk_data_sources_subscription_id_core_subscriptions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["type_id"],
            ["object_types.id"],
            name=op.f("fk_data_sources_type_id_object_types"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_data_sources_workspace_id_workspaces"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_data_sources")),
        sa.UniqueConstraint("slug", name=op.f("uq_data_sources_slug")),
    )
    op.create_index(
        op.f("ix_data_sources_subscription_id"),
        "data_sources",
        ["subscription_id"],
        unique=False,
    )
    op.create_table(
        "home_metrics",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("metric_id", sa.UUID(), nullable=False),
        sa.Column("home_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("split", sa.String(length=100), nullable=True),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_home_metrics_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["metric_id"],
            ["metric_defs.id"],
            name=op.f("fk_home_metrics_metric_id_metric_defs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_home_metrics_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_home_metrics")),
        sa.UniqueConstraint(
            "workspace_id", "metric_id", name="uq_home_metrics_workspace_metric"
        ),
    )
    op.create_index(
        op.f("ix_home_metrics_metric_id"), "home_metrics", ["metric_id"], unique=False
    )
    op.create_index(
        op.f("ix_home_metrics_workspace_id"), "home_metrics", ["workspace_id"], unique=False
    )
    op.create_table(
        "metric_alerts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("metric_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("recipe", sa.String(length=20), nullable=False),
        sa.Column(
            "params",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_id", sa.UUID(), nullable=True),
        sa.Column("last_status", sa.String(length=20), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["metric_id"],
            ["metric_defs.id"],
            name=op.f("fk_metric_alerts_metric_id_metric_defs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_metric_alerts_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_metric_alerts")),
    )
    op.create_index(
        op.f("ix_metric_alerts_metric_id"), "metric_alerts", ["metric_id"], unique=False
    )
    op.create_index(
        op.f("ix_metric_alerts_owner_id"), "metric_alerts", ["owner_id"], unique=False
    )
    op.create_table(
        "metric_insights",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("metric_id", sa.UUID(), nullable=False),
        sa.Column("key", sa.String(length=300), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("recipe", sa.String(length=16), nullable=False),
        sa.Column(
            "values",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("score", sa.Float(), server_default="0", nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=True),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dismissed_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(
            ["metric_id"],
            ["metric_defs.id"],
            name=op.f("fk_metric_insights_metric_id_metric_defs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_metric_insights")),
        sa.UniqueConstraint("metric_id", "key", name="uq_metric_insights_key"),
    )
    op.create_index(
        "ix_metric_insights_first_seen", "metric_insights", ["first_seen_at"], unique=False
    )
    op.create_table(
        "metric_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("metric_id", sa.UUID(), nullable=False),
        sa.Column("job_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="running", nullable=False),
        sa.Column("mode", sa.String(length=12), server_default="full", nullable=False),
        sa.Column("spec_hash", sa.String(length=64), server_default="", nullable=False),
        sa.Column("periods", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("note", sa.String(length=300), server_default="", nullable=False),
        sa.Column("watermark", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rows", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("cells", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "stats",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["metric_id"],
            ["metric_defs.id"],
            name=op.f("fk_metric_runs_metric_id_metric_defs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_metric_runs")),
    )
    op.create_index(
        op.f("ix_metric_runs_metric_id"), "metric_runs", ["metric_id"], unique=False
    )
    op.create_index(
        "ix_metric_runs_metric_started",
        "metric_runs",
        ["metric_id", "started_at"],
        unique=False,
    )
    op.create_table(
        "object_aliases",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("object_id", sa.UUID(), nullable=False),
        sa.Column("type_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=80), server_default="alias", nullable=False),
        sa.Column("value", sa.String(length=200), nullable=False),
        sa.Column("norm", sa.String(length=200), nullable=False),
        sa.Column("source", sa.String(length=80), server_default="", nullable=False),
        sa.Column("note", sa.String(length=200), server_default="", nullable=False),
        sa.Column("verified_by_id", sa.UUID(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["object_id"],
            ["objects.id"],
            name=op.f("fk_object_aliases_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["type_id"],
            ["object_types.id"],
            name=op.f("fk_object_aliases_type_id_object_types"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by_id"],
            ["users.id"],
            name=op.f("fk_object_aliases_verified_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_object_aliases")),
        sa.UniqueConstraint("type_id", "kind", "norm", name="uq_object_aliases_value"),
    )
    op.create_index(
        "ix_object_aliases_lookup", "object_aliases", ["type_id", "norm"], unique=False
    )
    op.create_index("ix_object_aliases_object", "object_aliases", ["object_id"], unique=False)
    op.create_index(
        "ix_object_aliases_value_bigram",
        "object_aliases",
        [sa.literal_column("sp_bigrams(value)")],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_object_aliases_value_trgm",
        "object_aliases",
        ["value"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"value": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_object_aliases_verified",
        "object_aliases",
        ["type_id", "verified_at"],
        unique=False,
    )
    op.create_table(
        "object_document_mentions",
        sa.Column("object_id", sa.UUID(), nullable=False),
        sa.Column("key", sa.String(length=80), nullable=False),
        sa.Column("target_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["object_id"],
            ["objects.id"],
            name=op.f("fk_object_document_mentions_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["target_id"],
            ["objects.id"],
            name=op.f("fk_object_document_mentions_target_id_objects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "object_id", "key", "target_id", name=op.f("pk_object_document_mentions")
        ),
    )
    op.create_index(
        op.f("ix_object_document_mentions_target_id"),
        "object_document_mentions",
        ["target_id"],
        unique=False,
    )
    op.create_table(
        "object_document_revisions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("object_id", sa.UUID(), nullable=False),
        sa.Column("key", sa.String(length=80), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), server_default="", nullable=False),
        sa.Column("chars", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column("via", sa.String(length=120), server_default="", nullable=False),
        sa.Column("note", sa.String(length=200), server_default="", nullable=False),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_object_document_revisions_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["object_id"],
            ["objects.id"],
            name=op.f("fk_object_document_revisions_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_object_document_revisions")),
        sa.UniqueConstraint(
            "object_id", "key", "revision", name=op.f("uq_object_document_revisions_object_id")
        ),
    )
    op.create_table(
        "object_documents",
        sa.Column("object_id", sa.UUID(), nullable=False),
        sa.Column("key", sa.String(length=80), nullable=False),
        sa.Column("body", sa.Text(), server_default="", nullable=False),
        sa.Column("revision", sa.Integer(), server_default="0", nullable=False),
        sa.Column("chars", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by_id", sa.UUID(), nullable=True),
        sa.Column("updated_via", sa.String(length=120), server_default="", nullable=False),
        sa.ForeignKeyConstraint(
            ["object_id"],
            ["objects.id"],
            name=op.f("fk_object_documents_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_id"],
            ["users.id"],
            name=op.f("fk_object_documents_updated_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("object_id", "key", name=op.f("pk_object_documents")),
    )
    op.create_table(
        "object_embeddings",
        sa.Column("object_id", sa.UUID(), nullable=False),
        sa.Column("part", sa.String(length=200), nullable=False),
        sa.Column("type_id", sa.UUID(), nullable=False),
        sa.Column("heading", sa.String(length=300), server_default="", nullable=False),
        sa.Column("anchor", sa.String(length=300), server_default="", nullable=False),
        sa.Column("text_hash", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column(
            "embedded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("embedding", _Vector(), nullable=False),
        sa.ForeignKeyConstraint(
            ["object_id"],
            ["objects.id"],
            name=op.f("fk_object_embeddings_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["type_id"],
            ["object_types.id"],
            name=op.f("fk_object_embeddings_type_id_object_types"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("object_id", "part", name=op.f("pk_object_embeddings")),
    )
    op.create_index(
        "ix_object_embeddings_hnsw",
        "object_embeddings",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "extensions.vector_cosine_ops"},
    )
    op.create_index(
        "ix_object_embeddings_text_hash", "object_embeddings", ["text_hash"], unique=False
    )
    op.create_index(
        op.f("ix_object_embeddings_type_id"), "object_embeddings", ["type_id"], unique=False
    )
    op.create_table(
        "object_refs",
        sa.Column("src_id", sa.UUID(), nullable=False),
        sa.Column("key", sa.String(length=48), nullable=False),
        sa.Column("dst_id", sa.UUID(), nullable=False),
        sa.Column("src_type_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["src_id"],
            ["objects.id"],
            name=op.f("fk_object_refs_src_id_objects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("src_id", "key", "dst_id", name=op.f("pk_object_refs")),
    )
    op.create_index("ix_object_refs_dst", "object_refs", ["dst_id", "key"], unique=False)
    op.create_index(
        "ix_object_refs_src_type", "object_refs", ["src_type_id", "key"], unique=False
    )
    op.create_table(
        "object_watches",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("object_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["object_id"],
            ["objects.id"],
            name=op.f("fk_object_watches_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_object_watches_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_object_watches")),
        sa.UniqueConstraint("object_id", "user_id", name="uq_object_watches_pair"),
    )
    op.create_index(
        op.f("ix_object_watches_object_id"), "object_watches", ["object_id"], unique=False
    )
    op.create_index(
        op.f("ix_object_watches_user_id"), "object_watches", ["user_id"], unique=False
    )
    op.create_table(
        "object_years",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("object_id", sa.UUID(), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["object_id"],
            ["objects.id"],
            name=op.f("fk_object_years_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_object_years")),
        sa.UniqueConstraint("object_id", "year", name="uq_object_years_object_year"),
    )
    op.create_index(
        op.f("ix_object_years_object_id"), "object_years", ["object_id"], unique=False
    )
    op.create_index(op.f("ix_object_years_year"), "object_years", ["year"], unique=False)
    op.create_table(
        "search_misses",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("scope", sa.String(length=32), server_default="", nullable=False),
        sa.Column("norm", sa.String(length=200), nullable=False),
        sa.Column("text", sa.String(length=200), nullable=False),
        sa.Column("hits", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "askers",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "vias",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("status", sa.String(length=12), server_default="pending", nullable=False),
        sa.Column("object_id", sa.UUID(), nullable=True),
        sa.Column("decided_by_id", sa.UUID(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "first_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("suggested", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("suggested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("suggest_note", sa.String(length=300), server_default="", nullable=False),
        sa.ForeignKeyConstraint(
            ["decided_by_id"],
            ["users.id"],
            name=op.f("fk_search_misses_decided_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["object_id"],
            ["objects.id"],
            name=op.f("fk_search_misses_object_id_objects"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_search_misses")),
        sa.UniqueConstraint("scope", "norm", name="uq_search_misses_scope_norm"),
    )
    op.create_index("ix_search_misses_last_at", "search_misses", ["last_at"], unique=False)
    op.create_index(
        "ix_search_misses_status_hits", "search_misses", ["status", "hits"], unique=False
    )
    op.create_table(
        "semantic_marks",
        sa.Column("object_id", sa.UUID(), nullable=False),
        sa.Column("type_id", sa.UUID(), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.ForeignKeyConstraint(
            ["object_id"],
            ["objects.id"],
            name=op.f("fk_semantic_marks_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["type_id"],
            ["object_types.id"],
            name=op.f("fk_semantic_marks_type_id_object_types"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("object_id", name=op.f("pk_semantic_marks")),
    )
    op.create_index(
        op.f("ix_semantic_marks_type_id"), "semantic_marks", ["type_id"], unique=False
    )
    op.create_table(
        "slides",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("template_id", sa.UUID(), nullable=False),
        sa.Column("subject_id", sa.UUID(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column(
            "content",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("author_id", sa.UUID(), nullable=True),
        sa.Column("author_name", sa.String(length=100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["users.id"],
            name=op.f("fk_slides_author_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["deleted_by_id"],
            ["users.id"],
            name=op.f("fk_slides_deleted_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["subject_id"],
            ["objects.id"],
            name=op.f("fk_slides_subject_id_objects"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["slide_templates.id"],
            name=op.f("fk_slides_template_id_slide_templates"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_slides")),
    )
    op.create_index(op.f("ix_slides_created_at"), "slides", ["created_at"], unique=False)
    op.create_index(op.f("ix_slides_deleted_at"), "slides", ["deleted_at"], unique=False)
    op.create_index(op.f("ix_slides_subject_id"), "slides", ["subject_id"], unique=False)
    op.create_index(op.f("ix_slides_template_id"), "slides", ["template_id"], unique=False)
    op.create_table(
        "webhook_deliveries",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("webhook_id", sa.UUID(), nullable=False),
        sa.Column("event", sa.String(length=60), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("response_code", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["webhook_id"],
            ["webhooks.id"],
            name=op.f("fk_webhook_deliveries_webhook_id_webhooks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_webhook_deliveries")),
    )
    op.create_index(
        "ix_webhook_deliveries_hook_created",
        "webhook_deliveries",
        ["webhook_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_webhook_deliveries_status"), "webhook_deliveries", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_webhook_deliveries_webhook_id"),
        "webhook_deliveries",
        ["webhook_id"],
        unique=False,
    )
    op.create_table(
        "data_source_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="planned", nullable=False),
        sa.Column("applied", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("actor_label", sa.String(length=200), server_default="", nullable=False),
        sa.Column("rows_seen", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "counts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "errors",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("error_kind", sa.String(length=16), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["data_sources.id"],
            name=op.f("fk_data_source_runs_source_id_data_sources"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_data_source_runs")),
    )
    op.create_index(
        op.f("ix_data_source_runs_source_id"), "data_source_runs", ["source_id"], unique=False
    )
    op.create_index(
        "ix_data_source_runs_source_started",
        "data_source_runs",
        ["source_id", "started_at"],
        unique=False,
    )
    op.create_table(
        "metric_alert_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("alert_id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=True),
        sa.Column("key", sa.String(length=300), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("baseline", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["alert_id"],
            ["metric_alerts.id"],
            name=op.f("fk_metric_alert_events_alert_id_metric_alerts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_metric_alert_events")),
        sa.UniqueConstraint("alert_id", "key", name="uq_metric_alert_events_key"),
    )
    op.create_index(
        "ix_metric_alert_events_alert_created",
        "metric_alert_events",
        ["alert_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "metric_values",
        sa.Column("metric_id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("cell_hash", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=True),
        sa.Column("period", sa.Date(), nullable=True),
        sa.Column("cohort", sa.Date(), nullable=True),
        sa.Column("age", sa.Integer(), nullable=True),
        sa.Column(
            "dims",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("count", sa.BigInteger(), nullable=False),
        sa.Column("value_count", sa.BigInteger(), nullable=False),
        sa.Column("sum", sa.Float(), nullable=True),
        sa.Column("min", sa.Float(), nullable=True),
        sa.Column("max", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(
            ["metric_id"],
            ["metric_defs.id"],
            name=op.f("fk_metric_values_metric_id_metric_defs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["metric_runs.id"],
            name=op.f("fk_metric_values_run_id_metric_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "metric_id", "run_id", "cell_hash", name=op.f("pk_metric_values")
        ),
    )
    op.create_index(
        "ix_metric_values_cohort",
        "metric_values",
        ["metric_id", "run_id", "cohort"],
        unique=False,
    )
    op.create_index(
        "ix_metric_values_dims",
        "metric_values",
        ["dims"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"dims": "jsonb_path_ops"},
    )
    op.create_index(
        "ix_metric_values_period",
        "metric_values",
        ["metric_id", "run_id", "period"],
        unique=False,
    )
    op.create_table(
        "object_relations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("src_object_id", sa.UUID(), nullable=False),
        sa.Column("dst_object_id", sa.UUID(), nullable=False),
        sa.Column("relation", sa.String(length=32), nullable=False),
        sa.Column(
            "properties",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("evidence_note", sa.String(length=500), server_default="", nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("datasource_id", sa.UUID(), nullable=True),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("effectivity", sa.Boolean(), nullable=True),
        sa.Column("pinned_revision", sa.Text(), nullable=True),
        sa.Column("pinned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("datasource_seen_at", sa.DateTime(timezone=True), nullable=True),
        postgresql.ExcludeConstraint(
            (sa.column("src_object_id"), "="),
            (sa.column("dst_object_id"), "="),
            (sa.column("relation"), "="),
            (sa.text("daterange(valid_from, valid_to, '[)')"), "&&"),
            where=sa.text("effectivity"),
            using="gist",
            name="ex_object_relations_period",
        ),
        sa.CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_from < valid_to",
            name=op.f("ck_object_relations_period"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_object_relations_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["datasource_id"],
            ["data_sources.id"],
            name=op.f("fk_object_relations_datasource_id_data_sources"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["dst_object_id"],
            ["objects.id"],
            name=op.f("fk_object_relations_dst_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["src_object_id"],
            ["objects.id"],
            name=op.f("fk_object_relations_src_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_object_relations")),
    )
    op.create_index(
        "ix_object_relations_datasource",
        "object_relations",
        ["datasource_id"],
        unique=False,
        postgresql_where=sa.text("datasource_id IS NOT NULL"),
    )
    op.create_index(
        "ix_object_relations_dst",
        "object_relations",
        ["dst_object_id", "relation"],
        unique=False,
    )
    op.create_index(
        op.f("ix_object_relations_dst_object_id"),
        "object_relations",
        ["dst_object_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_object_relations_relation"), "object_relations", ["relation"], unique=False
    )
    op.create_index(
        "ix_object_relations_src",
        "object_relations",
        ["src_object_id", "relation"],
        unique=False,
    )
    op.create_index(
        op.f("ix_object_relations_src_object_id"),
        "object_relations",
        ["src_object_id"],
        unique=False,
    )
    op.create_index(
        "ix_object_relations_updated",
        "object_relations",
        ["relation", "updated_at"],
        unique=False,
    )
    op.create_index(
        "uq_object_relations_edge",
        "object_relations",
        ["src_object_id", "dst_object_id", "relation"],
        unique=True,
        postgresql_where=sa.text("effectivity IS NULL"),
    )
    op.create_table(
        "slide_refs",
        sa.Column("slide_id", sa.UUID(), nullable=False),
        sa.Column("object_id", sa.UUID(), nullable=False),
        sa.Column("area_key", sa.String(length=40), nullable=False),
        sa.Column(
            "seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["object_id"],
            ["objects.id"],
            name=op.f("fk_slide_refs_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["slide_id"],
            ["slides.id"],
            name=op.f("fk_slide_refs_slide_id_slides"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "slide_id", "object_id", "area_key", name=op.f("pk_slide_refs")
        ),
    )
    op.create_index(op.f("ix_slide_refs_object_id"), "slide_refs", ["object_id"], unique=False)
    op.create_table(
        "relation_proposals",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("relation", sa.String(length=32), nullable=False),
        sa.Column("src_object_id", sa.UUID(), nullable=False),
        sa.Column("dst_object_id", sa.UUID(), nullable=False),
        sa.Column(
            "properties",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("evidence_note", sa.String(length=500), server_default="", nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("origin", sa.String(length=20), server_default="user", nullable=False),
        sa.Column("origin_ref", sa.String(length=200), server_default="", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="proposed", nullable=False),
        sa.Column("proposed_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("decided_by_id", sa.UUID(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.String(length=500), server_default="", nullable=False),
        sa.Column("relation_id", sa.UUID(), nullable=True),
        sa.CheckConstraint(
            "origin IN ('user', 'mcp', 'rule', 'datasource', 'import')",
            name=op.f("ck_relation_proposals_origin"),
        ),
        sa.CheckConstraint(
            "status IN ('proposed', 'accepted', 'rejected')",
            name=op.f("ck_relation_proposals_status"),
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name=op.f("ck_relation_proposals_confidence"),
        ),
        sa.CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_from < valid_to",
            name=op.f("ck_relation_proposals_period"),
        ),
        sa.ForeignKeyConstraint(
            ["decided_by_id"],
            ["users.id"],
            name=op.f("fk_relation_proposals_decided_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["dst_object_id"],
            ["objects.id"],
            name=op.f("fk_relation_proposals_dst_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["proposed_by_id"],
            ["users.id"],
            name=op.f("fk_relation_proposals_proposed_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["relation_id"],
            ["object_relations.id"],
            name=op.f("fk_relation_proposals_relation_id_object_relations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["src_object_id"],
            ["objects.id"],
            name=op.f("fk_relation_proposals_src_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_relation_proposals")),
    )
    op.create_index(
        "ix_relation_proposals_dst",
        "relation_proposals",
        ["dst_object_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_relation_proposals_open_created",
        "relation_proposals",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'proposed'"),
    )
    op.create_index(
        "ix_relation_proposals_relation_id",
        "relation_proposals",
        ["relation_id"],
        unique=False,
        postgresql_where=sa.text("relation_id IS NOT NULL"),
    )
    op.create_index(
        "ix_relation_proposals_src",
        "relation_proposals",
        ["src_object_id", "status"],
        unique=False,
    )
    op.create_index(
        "uq_relation_proposals_open",
        "relation_proposals",
        ["relation", "src_object_id", "dst_object_id"],
        unique=True,
        postgresql_where=sa.text("status = 'proposed'"),
    )
    op.drop_index(op.f("ix_ontology_objects_type_active"), table_name="ontology_objects")
    op.drop_table("ontology_objects")
    op.drop_index(op.f("ix_ontology_sync_runs_started_at"), table_name="ontology_sync_runs")
    op.drop_table("ontology_sync_runs")
    op.drop_index(op.f("ix_ontology_relations_dst"), table_name="ontology_relations")
    op.drop_index(op.f("ix_ontology_relations_src"), table_name="ontology_relations")
    op.drop_table("ontology_relations")
    op.drop_table("ontology_types")
    op.add_column("attachments", sa.Column("media", sa.String(length=8), nullable=True))
    op.add_column("attachments", sa.Column("width", sa.Integer(), nullable=True))
    op.add_column("attachments", sa.Column("height", sa.Integer(), nullable=True))
    op.add_column("attachments", sa.Column("thumb_path", sa.String(length=300), nullable=True))
    op.add_column(
        "users", sa.Column("session_epoch", sa.Integer(), server_default="0", nullable=False)
    )
    op.drop_column("workspaces", "restricted")
    for ddl in (*TRIGGERS, *STATISTICS):
        bind.exec_driver_sql(ddl)


def downgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column(
            "restricted",
            sa.BOOLEAN(),
            server_default=sa.text("false"),
            autoincrement=False,
            nullable=False,
        ),
    )
    op.drop_column("users", "session_epoch")
    op.drop_column("attachments", "thumb_path")
    op.drop_column("attachments", "height")
    op.drop_column("attachments", "width")
    op.drop_column("attachments", "media")
    op.create_table(
        "ontology_types",
        sa.Column("slug", sa.VARCHAR(length=120), autoincrement=False, nullable=False),
        sa.Column(
            "label",
            sa.VARCHAR(length=200),
            server_default=sa.text("''::character varying"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "properties",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "relations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "relation_kinds",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("source_count", sa.INTEGER(), autoincrement=False, nullable=True),
        sa.Column(
            "published",
            sa.BOOLEAN(),
            server_default=sa.text("true"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "enabled",
            sa.BOOLEAN(),
            server_default=sa.text("true"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("rows_as_of", sa.VARCHAR(length=40), autoincrement=False, nullable=True),
        sa.Column(
            "relations_as_of", sa.VARCHAR(length=40), autoincrement=False, nullable=True
        ),
        sa.Column(
            "full_at", postgresql.TIMESTAMP(timezone=True), autoincrement=False, nullable=True
        ),
        sa.Column(
            "synced_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "last_error",
            sa.TEXT(),
            server_default=sa.text("''::text"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("slug", name=op.f("pk_ontology_types")),
    )
    op.create_table(
        "ontology_relations",
        sa.Column("id", sa.UUID(), autoincrement=False, nullable=False),
        sa.Column("src_type", sa.VARCHAR(length=120), autoincrement=False, nullable=False),
        sa.Column("src_key", sa.VARCHAR(length=255), autoincrement=False, nullable=False),
        sa.Column("relation", sa.VARCHAR(length=120), autoincrement=False, nullable=False),
        sa.Column(
            "dst_type",
            sa.VARCHAR(length=120),
            server_default=sa.text("''::character varying"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("dst_key", sa.VARCHAR(length=255), autoincrement=False, nullable=False),
        sa.Column(
            "evidence_note",
            sa.TEXT(),
            server_default=sa.text("''::text"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "properties",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "source_updated_at",
            sa.VARCHAR(length=40),
            server_default=sa.text("''::character varying"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "synced_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["src_type"],
            ["ontology_types.slug"],
            name=op.f("fk_ontology_relations_src_type_ontology_types"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ontology_relations")),
        sa.UniqueConstraint(
            "src_type",
            "src_key",
            "relation",
            "dst_key",
            "dst_type",
            name=op.f("uq_ontology_relations_edge"),
            postgresql_include=[],
            postgresql_nulls_not_distinct=False,
        ),
    )
    op.create_index(
        op.f("ix_ontology_relations_src"),
        "ontology_relations",
        ["src_type", "src_key"],
        unique=False,
    )
    op.create_index(
        op.f("ix_ontology_relations_dst"),
        "ontology_relations",
        ["dst_type", "dst_key"],
        unique=False,
    )
    op.create_table(
        "ontology_sync_runs",
        sa.Column("id", sa.UUID(), autoincrement=False, nullable=False),
        sa.Column(
            "trigger",
            sa.VARCHAR(length=20),
            server_default=sa.text("'timer'::character varying"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "full",
            sa.BOOLEAN(),
            server_default=sa.text("false"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.VARCHAR(length=20),
            server_default=sa.text("'running'::character varying"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "revision",
            sa.VARCHAR(length=80),
            server_default=sa.text("''::character varying"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "summary",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "error",
            sa.TEXT(),
            server_default=sa.text("''::text"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("actor_id", sa.UUID(), autoincrement=False, nullable=True),
        sa.Column(
            "started_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "finished_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_ontology_sync_runs_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ontology_sync_runs")),
    )
    op.create_index(
        op.f("ix_ontology_sync_runs_started_at"),
        "ontology_sync_runs",
        ["started_at"],
        unique=False,
    )
    op.create_table(
        "ontology_objects",
        sa.Column("id", sa.UUID(), autoincrement=False, nullable=False),
        sa.Column("type_slug", sa.VARCHAR(length=120), autoincrement=False, nullable=False),
        sa.Column("key", sa.VARCHAR(length=255), autoincrement=False, nullable=False),
        sa.Column(
            "label",
            sa.VARCHAR(length=500),
            server_default=sa.text("''::character varying"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.VARCHAR(length=40),
            server_default=sa.text("''::character varying"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "properties",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "active",
            sa.BOOLEAN(),
            server_default=sa.text("true"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "removed_reason",
            sa.VARCHAR(length=20),
            server_default=sa.text("''::character varying"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("merged_into", sa.VARCHAR(length=255), autoincrement=False, nullable=True),
        sa.Column(
            "previous_keys",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "source_updated_at",
            sa.VARCHAR(length=40),
            server_default=sa.text("''::character varying"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "synced_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["type_slug"],
            ["ontology_types.slug"],
            name=op.f("fk_ontology_objects_type_slug_ontology_types"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ontology_objects")),
        sa.UniqueConstraint(
            "type_slug",
            "key",
            name=op.f("uq_ontology_objects_type_key"),
            postgresql_include=[],
            postgresql_nulls_not_distinct=False,
        ),
    )
    op.create_index(
        op.f("ix_ontology_objects_type_active"),
        "ontology_objects",
        ["type_slug", "active"],
        unique=False,
    )
    op.drop_index(
        "uq_relation_proposals_open",
        table_name="relation_proposals",
        postgresql_where=sa.text("status = 'proposed'"),
    )
    op.drop_index("ix_relation_proposals_src", table_name="relation_proposals")
    op.drop_index(
        "ix_relation_proposals_relation_id",
        table_name="relation_proposals",
        postgresql_where=sa.text("relation_id IS NOT NULL"),
    )
    op.drop_index(
        "ix_relation_proposals_open_created",
        table_name="relation_proposals",
        postgresql_where=sa.text("status = 'proposed'"),
    )
    op.drop_index("ix_relation_proposals_dst", table_name="relation_proposals")
    op.drop_table("relation_proposals")
    op.drop_index(op.f("ix_slide_refs_object_id"), table_name="slide_refs")
    op.drop_table("slide_refs")
    op.drop_index(
        "uq_object_relations_edge",
        table_name="object_relations",
        postgresql_where=sa.text("effectivity IS NULL"),
    )
    op.drop_index("ix_object_relations_updated", table_name="object_relations")
    op.drop_index(op.f("ix_object_relations_src_object_id"), table_name="object_relations")
    op.drop_index("ix_object_relations_src", table_name="object_relations")
    op.drop_index(op.f("ix_object_relations_relation"), table_name="object_relations")
    op.drop_index(op.f("ix_object_relations_dst_object_id"), table_name="object_relations")
    op.drop_index("ix_object_relations_dst", table_name="object_relations")
    op.drop_index(
        "ix_object_relations_datasource",
        table_name="object_relations",
        postgresql_where=sa.text("datasource_id IS NOT NULL"),
    )
    op.drop_table("object_relations")
    op.drop_index("ix_metric_values_period", table_name="metric_values")
    op.drop_index(
        "ix_metric_values_dims",
        table_name="metric_values",
        postgresql_using="gin",
        postgresql_ops={"dims": "jsonb_path_ops"},
    )
    op.drop_index("ix_metric_values_cohort", table_name="metric_values")
    op.drop_table("metric_values")
    op.drop_index("ix_metric_alert_events_alert_created", table_name="metric_alert_events")
    op.drop_table("metric_alert_events")
    op.drop_index("ix_data_source_runs_source_started", table_name="data_source_runs")
    op.drop_index(op.f("ix_data_source_runs_source_id"), table_name="data_source_runs")
    op.drop_table("data_source_runs")
    op.drop_index(op.f("ix_webhook_deliveries_webhook_id"), table_name="webhook_deliveries")
    op.drop_index(op.f("ix_webhook_deliveries_status"), table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_hook_created", table_name="webhook_deliveries")
    op.drop_table("webhook_deliveries")
    op.drop_index(op.f("ix_slides_template_id"), table_name="slides")
    op.drop_index(op.f("ix_slides_subject_id"), table_name="slides")
    op.drop_index(op.f("ix_slides_deleted_at"), table_name="slides")
    op.drop_index(op.f("ix_slides_created_at"), table_name="slides")
    op.drop_table("slides")
    op.drop_index(op.f("ix_semantic_marks_type_id"), table_name="semantic_marks")
    op.drop_table("semantic_marks")
    op.drop_index("ix_search_misses_status_hits", table_name="search_misses")
    op.drop_index("ix_search_misses_last_at", table_name="search_misses")
    op.drop_table("search_misses")
    op.drop_index(op.f("ix_object_years_year"), table_name="object_years")
    op.drop_index(op.f("ix_object_years_object_id"), table_name="object_years")
    op.drop_table("object_years")
    op.drop_index(op.f("ix_object_watches_user_id"), table_name="object_watches")
    op.drop_index(op.f("ix_object_watches_object_id"), table_name="object_watches")
    op.drop_table("object_watches")
    op.drop_index("ix_object_refs_src_type", table_name="object_refs")
    op.drop_index("ix_object_refs_dst", table_name="object_refs")
    op.drop_table("object_refs")
    op.drop_index(op.f("ix_object_embeddings_type_id"), table_name="object_embeddings")
    op.drop_index("ix_object_embeddings_text_hash", table_name="object_embeddings")
    op.drop_index(
        "ix_object_embeddings_hnsw",
        table_name="object_embeddings",
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "extensions.vector_cosine_ops"},
    )
    op.drop_table("object_embeddings")
    op.drop_table("object_documents")
    op.drop_table("object_document_revisions")
    op.drop_index(
        op.f("ix_object_document_mentions_target_id"), table_name="object_document_mentions"
    )
    op.drop_table("object_document_mentions")
    op.drop_index("ix_object_aliases_verified", table_name="object_aliases")
    op.drop_index(
        "ix_object_aliases_value_trgm",
        table_name="object_aliases",
        postgresql_using="gin",
        postgresql_ops={"value": "gin_trgm_ops"},
    )
    op.drop_index(
        "ix_object_aliases_value_bigram", table_name="object_aliases", postgresql_using="gin"
    )
    op.drop_index("ix_object_aliases_object", table_name="object_aliases")
    op.drop_index("ix_object_aliases_lookup", table_name="object_aliases")
    op.drop_table("object_aliases")
    op.drop_index("ix_metric_runs_metric_started", table_name="metric_runs")
    op.drop_index(op.f("ix_metric_runs_metric_id"), table_name="metric_runs")
    op.drop_table("metric_runs")
    op.drop_index("ix_metric_insights_first_seen", table_name="metric_insights")
    op.drop_table("metric_insights")
    op.drop_index(op.f("ix_metric_alerts_owner_id"), table_name="metric_alerts")
    op.drop_index(op.f("ix_metric_alerts_metric_id"), table_name="metric_alerts")
    op.drop_table("metric_alerts")
    op.drop_index(op.f("ix_home_metrics_workspace_id"), table_name="home_metrics")
    op.drop_index(op.f("ix_home_metrics_metric_id"), table_name="home_metrics")
    op.drop_table("home_metrics")
    op.drop_index(op.f("ix_data_sources_subscription_id"), table_name="data_sources")
    op.drop_table("data_sources")
    op.drop_index("ix_bundle_undo_entries_run", table_name="bundle_undo_entries")
    op.drop_table("bundle_undo_entries")
    op.drop_index(op.f("ix_board_comments_post_id"), table_name="board_comments")
    op.drop_table("board_comments")
    op.drop_index(op.f("ix_attachment_tickets_user_id"), table_name="attachment_tickets")
    op.drop_table("attachment_tickets")
    op.drop_table("webhooks")
    op.drop_index(op.f("ix_slide_templates_subject_type_id"), table_name="slide_templates")
    op.drop_table("slide_templates")
    op.drop_table("semantic_targets")
    op.drop_index(op.f("ix_saved_views_workspace_id"), table_name="saved_views")
    op.drop_index("ix_saved_views_type_owner", table_name="saved_views")
    op.drop_index(op.f("ix_saved_views_type_id"), table_name="saved_views")
    op.drop_index(op.f("ix_saved_views_home_order"), table_name="saved_views")
    op.drop_table("saved_views")
    op.drop_index("ix_review_decisions_kind_at", table_name="review_decisions")
    op.drop_index("ix_review_decisions_item", table_name="review_decisions")
    op.drop_index("ix_review_decisions_batch", table_name="review_decisions")
    op.drop_table("review_decisions")
    op.drop_table("review_auto_rules")
    op.drop_table("platform_profile")
    # 정의 제안(SP 0107) — 스냅숏을 가리키므로 먼저.
    op.drop_index(
        "ix_ontology_proposals_open",
        table_name="ontology_proposals",
        postgresql_where=sa.text("status = 'proposed'"),
    )
    op.drop_index("ix_ontology_proposals_by", table_name="ontology_proposals")
    op.drop_table("ontology_proposals")
    op.drop_index(op.f("ix_ontology_snapshots_taken_at"), table_name="ontology_snapshots")
    op.drop_table("ontology_snapshots")
    op.drop_index("ix_objects_type_updated", table_name="objects")
    op.drop_index("ix_objects_type_status", table_name="objects")
    op.drop_index("ix_objects_type_label_lower", table_name="objects")
    op.drop_index(
        "ix_objects_type_key_norm",
        table_name="objects",
        postgresql_where=sa.text("key IS NOT NULL"),
    )
    op.drop_index(op.f("ix_objects_type_id"), table_name="objects")
    op.drop_index(op.f("ix_objects_owner_workspace_id"), table_name="objects")
    op.drop_index(
        "ix_objects_merged_into",
        table_name="objects",
        postgresql_where=sa.text("merged_into_id IS NOT NULL"),
    )
    op.drop_index(
        "ix_objects_label_trgm",
        table_name="objects",
        postgresql_using="gin",
        postgresql_ops={"label": "gin_trgm_ops"},
    )
    op.drop_index("ix_objects_label_bigram", table_name="objects", postgresql_using="gin")
    op.drop_index(op.f("ix_objects_label"), table_name="objects")
    op.drop_index("ix_objects_key_type", table_name="objects")
    op.drop_index(
        "ix_objects_key_trgm",
        table_name="objects",
        postgresql_using="gin",
        postgresql_ops={"key": "gin_trgm_ops"},
    )
    op.drop_index("ix_objects_key_bigram", table_name="objects", postgresql_using="gin")
    op.drop_index(op.f("ix_objects_deleted_at"), table_name="objects")
    op.drop_table("objects")
    op.drop_index("ix_object_links_src", table_name="object_links")
    op.drop_index(op.f("ix_object_links_relation"), table_name="object_links")
    op.drop_index("ix_object_links_dst", table_name="object_links")
    op.drop_table("object_links")
    op.drop_index(op.f("ix_metric_defs_source_type_id"), table_name="metric_defs")
    op.drop_table("metric_defs")
    op.drop_index(op.f("ix_jobs_workspace_id"), table_name="jobs")
    op.drop_index(op.f("ix_jobs_status"), table_name="jobs")
    op.drop_index(op.f("ix_jobs_kind"), table_name="jobs")
    op.drop_index(op.f("ix_jobs_created_at"), table_name="jobs")
    op.drop_table("jobs")
    op.drop_table("graph_map_hub_keys")
    op.drop_table("core_subscriptions")
    op.drop_index("ix_bundle_runs_at", table_name="bundle_runs")
    op.drop_table("bundle_runs")
    op.drop_index(op.f("ix_board_posts_deleted_at"), table_name="board_posts")
    op.drop_index(op.f("ix_board_posts_created_at"), table_name="board_posts")
    op.drop_table("board_posts")
    op.drop_table("object_types")
    op.drop_index("ix_graph_calc_similar_object", table_name="graph_calc_similar")
    op.drop_table("graph_calc_similar")
    op.drop_index("ix_graph_calc_scores_value", table_name="graph_calc_scores")
    op.drop_index("ix_graph_calc_scores_rank", table_name="graph_calc_scores")
    op.drop_index("ix_graph_calc_scores_object", table_name="graph_calc_scores")
    op.drop_table("graph_calc_scores")
    op.drop_table("graph_calc_clusters")
    op.drop_table("worker_heartbeats")
    op.drop_index(
        "ix_request_timings_tool",
        table_name="request_timings",
        postgresql_where=sa.text("tool IS NOT NULL"),
    )
    op.drop_index("ix_request_timings_route", table_name="request_timings")
    op.drop_index(op.f("ix_request_timings_created_at"), table_name="request_timings")
    op.drop_table("request_timings")
    op.drop_table("relation_types")
    op.drop_index(op.f("ix_property_defs_owner_id"), table_name="property_defs")
    op.drop_table("property_defs")
    op.drop_table("object_type_counts")
    op.drop_index("ix_relation_tombstones_removed", table_name="object_relation_tombstones")
    op.drop_index(
        op.f("ix_object_relation_tombstones_src_object_id"),
        table_name="object_relation_tombstones",
    )
    op.drop_index(
        op.f("ix_object_relation_tombstones_relation"), table_name="object_relation_tombstones"
    )
    op.drop_table("object_relation_tombstones")
    op.drop_table("object_interfaces")
    op.drop_index(op.f("ix_nav_groups_parent_id"), table_name="nav_groups")
    op.drop_table("nav_groups")
    op.drop_index(op.f("ix_job_files_sha256"), table_name="job_files")
    op.drop_index(op.f("ix_job_files_expires_at"), table_name="job_files")
    op.drop_table("job_files")
    op.drop_index(
        "ix_graph_map_points_hub", table_name="graph_map_points", postgresql_include=["id"]
    )
    op.drop_table("graph_map_points")
    op.drop_table("graph_map_masters")
    op.drop_index("ix_graph_map_links_b", table_name="graph_map_links")
    op.drop_index("ix_graph_map_links_a", table_name="graph_map_links")
    op.drop_table("graph_map_links")
    op.drop_table("graph_map_layouts")
    op.drop_index("ix_graph_map_frozen_hub", table_name="graph_map_frozen")
    op.drop_table("graph_map_frozen")
    op.drop_table("graph_map_counts")
    op.drop_table("graph_map_counted")
    op.drop_table("graph_edge_snapshots")
    op.drop_table("graph_calc_runs")
    op.drop_table("extension_states")
    op.drop_index(op.f("ix_cut_questions_created_at"), table_name="cut_questions")
    op.drop_table("cut_questions")
    for name in FUNCTION_NAMES:
        op.execute(f"DROP FUNCTION IF EXISTS public.{name}")
