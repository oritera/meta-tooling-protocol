from __future__ import annotations

import json
from types import SimpleNamespace
from pathlib import Path

from mtp.core import openapi_doc as openapi_doc_module
from mtp.core.openapi_doc import (
    infer_sdk_type,
    openapi_docs,
    openapi_list_namespaces,
    openapi_list_toolsets,
    openapi_list_tools,
    openapi_tool_docs,
)
from mtp.infra.models import InfraManager, OpenApiInfra


def _write_text(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def test_openapi_docs_support_filters_and_request_body(tmp_path: Path) -> None:
    openapi_doc_module._OPENAPI_SPEC_CACHE.clear()

    spec_dir = tmp_path / "petapi"
    spec_dir.mkdir()
    _write_text(
        spec_dir / "openapi.yaml",
        "\n".join(
            [
                "openapi: 3.0.0",
                "info:",
                "  title: Pet API",
                "  description: Manage pets.",
                "tags:",
                "  - name: pets",
                "    description: Pet operations.",
                "paths:",
                "  /pets:",
                "    get:",
                "      operationId: listPets",
                "      tags: [pets]",
                "      summary: List pets",
                "      description: Returns pets.",
                "      parameters:",
                "        - name: limit",
                "          in: query",
                "          schema:",
                "            type: integer",
                "    post:",
                "      tags: [pets]",
                "      summary: Create pet",
                "      requestBody:",
                "        required: true",
            ]
        ),
    )

    entry = OpenApiInfra(type="openapi", name="petapi", source=spec_dir.as_uri())
    infra = InfraManager(infras=[entry])

    assert openapi_list_namespaces(infra) == ["petapi"]
    assert openapi_list_toolsets("petapi", infra) == ["pets"]
    assert set(openapi_list_tools("petapi", "pets", infra)) == {"listpets", "post__pets"}

    docs = openapi_docs(namespace="petapi", toolset="pets", tool="listpets", infra=infra)
    assert "# petapi" in docs
    assert "Manage pets." in docs
    assert "## pets" in docs
    assert "Pet operations." in docs
    assert "### listpets" in docs
    assert "GET /pets" in docs
    assert "List pets" in docs
    assert "post__pets" not in docs

    tool_docs = openapi_tool_docs(entry)
    post_doc = next(item for item in tool_docs if item.name == "post__pets")
    assert post_doc.signature == "def post__pets(body)"
    assert post_doc.description == "POST /pets\n\nCreate pet"


def test_openapi_default_tag_and_grpc_entries(tmp_path: Path) -> None:
    openapi_doc_module._OPENAPI_SPEC_CACHE.clear()

    spec_path = _write_text(
        tmp_path / "status.json",
        json.dumps(
            {
                "openapi": "3.0.0",
                "info": {"title": "Status API"},
                "paths": {
                    "/status": {
                        "get": {
                            "operationId": "get_status",
                            "summary": "Get status",
                        }
                    }
                },
            }
        ),
    )

    openapi_entry = OpenApiInfra(type="openapi", name="statusapi", source=str(spec_path))
    grpc_entry = OpenApiInfra(type="grpc", name="grpcapi", source="service.proto")
    infra = InfraManager(infras=[openapi_entry, grpc_entry])

    assert infer_sdk_type(SimpleNamespace(source="service.proto")) == "grpc"
    assert openapi_list_namespaces(infra) == ["statusapi"]
    assert openapi_list_toolsets("statusapi", infra) == ["default"]
    assert openapi_list_tools("statusapi", "default", infra) == ["get_status"]

    docs = openapi_docs(namespace="statusapi", toolset="default", infra=infra)
    assert "## default" in docs
    assert "### get_status" in docs
    assert "GET /status" in docs

    assert openapi_tool_docs(grpc_entry) == []


def test_openapi_docs_resolve_component_refs(tmp_path: Path) -> None:
    openapi_doc_module._OPENAPI_SPEC_CACHE.clear()

    spec_path = _write_text(
        tmp_path / "ref-spec.yaml",
        "\n".join(
            [
                "openapi: 3.0.0",
                "info:",
                "  title: Ref API",
                "components:",
                "  parameters:",
                "    PetId:",
                "      name: pet_id",
                "      in: path",
                "      required: true",
                "      schema:",
                "        type: integer",
                "  schemas:",
                "    PetUpdate:",
                "      type: object",
                "      required: [name]",
                "      properties:",
                "        name:",
                "          type: string",
                "paths:",
                "  /pets/{pet_id}:",
                "    put:",
                "      operationId: updatePet",
                "      tags: [pets]",
                "      parameters:",
                "        - $ref: '#/components/parameters/PetId'",
                "      requestBody:",
                "        required: true",
                "        content:",
                "          application/json:",
                "            schema:",
                "              $ref: '#/components/schemas/PetUpdate'",
            ]
        ),
    )

    entry = OpenApiInfra(type="openapi", name="refapi", source=str(spec_path))
    docs = openapi_tool_docs(entry)
    update_doc = next(item for item in docs if item.name == "updatepet")

    assert update_doc.toolset == "pets"
    assert update_doc.signature == "def updatepet(pet_id, name)"
