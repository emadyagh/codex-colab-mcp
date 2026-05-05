# Copyright 2026 Google Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import asyncio
from collections.abc import AsyncIterator
import contextlib
from contextlib import AsyncExitStack
import json
from fastmcp import FastMCP, Client
from fastmcp.client.transports import ClientTransport
from fastmcp.dependencies import CurrentContext
from fastmcp.server.context import Context
from fastmcp.server.middleware import Middleware, MiddlewareContext
from fastmcp.server.middleware.tool_injection import ToolInjectionMiddleware
from fastmcp.server.proxy import FastMCPProxy
from fastmcp.tools.tool import Tool, ToolResult
from mcp.client.session import ClientSession
from mcp.types import TextContent
import webbrowser

from colab_mcp.websocket_server import ColabWebSocketServer, COLAB, SCRATCH_PATH

UI_CONNECTION_TIMEOUT = 60.0  # secs

FE_CONNECTED_KEY = "fe_connected"
PROXY_TOKEN_KEY = "proxy_token"
PROXY_PORT_KEY = "proxy_port"
INJECTED_TOOL_NAME = "open_colab_browser_connection"

NOT_CONNECTED_MSG = (
    "Not connected to a Google Colab browser session. "
    "Please call open_colab_browser_connection first to establish a connection, "
    "then retry this tool."
)

REMOTE_TOOL_CANDIDATES = {
    "add_code_cell": ("add_code_cell", "add_cell"),
    "add_text_cell": ("add_text_cell", "add_markdown_cell", "add_text_cell"),
    "execute_cell": ("execute_cell", "run_cell", "run_code_cell"),
    "update_cell": ("update_cell", "edit_cell"),
    "list_cells": ("list_cells", "get_cells", "list_notebook_cells"),
    "read_cell": ("read_cell", "get_cell", "get_cell_content"),
    "delete_cell": ("delete_cell", "remove_cell"),
}

ARG_NAME_CANDIDATES = {
    "code": ("code", "content", "source", "text"),
    "content": ("content", "text", "markdown", "source", "code"),
    "language": ("language", "lang"),
    "cellIndex": ("cellIndex", "index", "position"),
    "cellId": ("cellId", "cell_id", "id"),
}


def _tool_input_schema(tool) -> dict:
    schema = getattr(tool, "inputSchema", None)
    if schema is None:
        schema = getattr(tool, "input_schema", None)
    return schema or {}


def _tool_property_names(tool) -> set[str]:
    properties = _tool_input_schema(tool).get("properties", {})
    if isinstance(properties, dict):
        return set(properties)
    return set()


def _tool_required_names(tool) -> set[str]:
    required = _tool_input_schema(tool).get("required", [])
    if isinstance(required, list):
        return set(required)
    return set()


def _first_present(mapping: dict[str, object], candidates: tuple[str, ...]) -> object | None:
    for key in candidates:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _extract_text_result(result: ToolResult | object) -> str:
    content = getattr(result, "content", None)
    if isinstance(content, list):
        parts = [item.text for item in content if hasattr(item, "text")]
        if parts:
            return "\n".join(parts)
    structured_content = getattr(result, "structured_content", None)
    if structured_content is not None:
        return str(structured_content)
    return str(result)


def _try_parse_json_text(text: str):
    try:
        return json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return None


def _make_stub_server(proxy_client: "ColabProxyClient | None" = None) -> FastMCP:
    """Pre-register notebook tools for clients that don't refresh tool lists."""
    stub = FastMCP("colab-notebook-stubs")

    @stub.tool(
        description=(
            "Add a new code cell to the Colab notebook. "
            "Requires an active browser connection via "
            "open_colab_browser_connection."
        )
    )
    async def add_code_cell(
        code: str = "",
        cellIndex: int = -1,
        language: str = "python",
    ) -> str:
        if proxy_client is not None:
            return await proxy_client.call_registered_tool(
                "add_code_cell",
                {"code": code, "cellIndex": cellIndex, "language": language},
            )
        return NOT_CONNECTED_MSG

    @stub.tool(
        description=(
            "Add a new text/markdown cell to the Colab notebook. "
            "Requires an active browser connection via "
            "open_colab_browser_connection."
        )
    )
    async def add_text_cell(
        content: str = "",
        cellIndex: int = -1,
    ) -> str:
        if proxy_client is not None:
            return await proxy_client.call_registered_tool(
                "add_text_cell", {"content": content, "cellIndex": cellIndex}
            )
        return NOT_CONNECTED_MSG

    @stub.tool(
        description=(
            "Execute a cell in the Colab notebook. "
            "Requires an active browser connection via "
            "open_colab_browser_connection."
        )
    )
    async def execute_cell(
        cellIndex: int = 0,
        cellId: str = "",
    ) -> str:
        if proxy_client is not None:
            return await proxy_client.call_registered_tool(
                "execute_cell", {"cellIndex": cellIndex, "cellId": cellId}
            )
        return NOT_CONNECTED_MSG

    @stub.tool(
        description=(
            "Update the contents of an existing cell in the Colab notebook. "
            "Requires an active browser connection via "
            "open_colab_browser_connection."
        )
    )
    async def update_cell(
        cellId: str = "",
        content: str = "",
    ) -> str:
        if proxy_client is not None:
            return await proxy_client.call_registered_tool(
                "update_cell", {"cellId": cellId, "content": content}
            )
        return NOT_CONNECTED_MSG

    @stub.tool(
        description=(
            "List notebook cells in the connected Colab session if the browser-side "
            "MCP supports it."
        )
    )
    async def list_cells() -> str:
        if proxy_client is not None:
            return await proxy_client.call_registered_tool("list_cells", {})
        return NOT_CONNECTED_MSG

    @stub.tool(
        description=(
            "Read an existing notebook cell by id or index if the browser-side MCP "
            "supports it."
        )
    )
    async def read_cell(
        cellId: str = "",
        cellIndex: int = 0,
    ) -> str:
        if proxy_client is not None:
            return await proxy_client.call_registered_tool(
                "read_cell", {"cellId": cellId, "cellIndex": cellIndex}
            )
        return NOT_CONNECTED_MSG

    @stub.tool(
        description=(
            "Delete a notebook cell by id or index if the browser-side MCP supports it."
        )
    )
    async def delete_cell(
        cellId: str = "",
        cellIndex: int = 0,
    ) -> str:
        if proxy_client is not None:
            return await proxy_client.call_registered_tool(
                "delete_cell", {"cellId": cellId, "cellIndex": cellIndex}
            )
        return NOT_CONNECTED_MSG

    @stub.tool(
        description=(
            "Inspect the currently connected browser-side Colab MCP tools and their "
            "input fields."
        )
    )
    async def inspect_colab_tools() -> str:
        if proxy_client is not None:
            return await proxy_client.describe_remote_tools()
        return NOT_CONNECTED_MSG

    return stub


class ColabTransport(ClientTransport):
    def __init__(self, wss: ColabWebSocketServer):
        self.wss = wss

    @contextlib.asynccontextmanager
    async def connect_session(self, **session_kwargs) -> AsyncIterator[ClientSession]:
        async with ClientSession(
            self.wss.read_stream, self.wss.write_stream, **session_kwargs
        ) as session:
            yield session

    def __repr__(self) -> str:
        return "<ColabSessionProxyTransport>"


class ColabProxyClient:
    def __init__(self, wss: ColabWebSocketServer):
        self.wss = wss
        self.stubbed_mcp_client = Client(_make_stub_server(self))
        self.proxy_mcp_client: Client | None = None
        self._exit_stack = AsyncExitStack()
        self._start_task = None

    def is_connected(self):
        return self.wss.connection_live.is_set() and self.proxy_mcp_client is not None

    async def await_proxy_connection(self):
        with contextlib.suppress(asyncio.TimeoutError):
            # wait for the connection to be live and for the proxy client to fully initialize
            connection_tasks = asyncio.gather(
                self.wss.connection_live.wait(), self._start_task
            )
            await asyncio.wait_for(
                connection_tasks,
                timeout=UI_CONNECTION_TIMEOUT,
            )

    def client_factory(self):
        # Always expose the local wrapper tools so the client sees a stable schema
        # before and after connection. The wrappers forward to the live proxy client
        # once the Colab browser session is connected.
        return self.stubbed_mcp_client

    async def call_registered_tool(
        self, local_tool_name: str, provided_args: dict[str, object]
    ) -> str:
        if not self.is_connected() or self.proxy_mcp_client is None:
            return NOT_CONNECTED_MSG

        remote_tool, remote_args = await self._resolve_remote_tool_call(
            local_tool_name, provided_args
        )
        if remote_tool is None:
            if local_tool_name == "read_cell":
                return await self._read_cell_via_list_cells(provided_args)
            return (
                f"Connected to Colab, but no compatible remote tool was found for "
                f"{local_tool_name!r}."
            )

        result = await self.proxy_mcp_client.call_tool(remote_tool.name, remote_args)
        return _extract_text_result(result)

    async def _read_cell_via_list_cells(self, provided_args: dict[str, object]) -> str:
        remote_tool, remote_args = await self._resolve_remote_tool_call("list_cells", {})
        if remote_tool is None or self.proxy_mcp_client is None:
            return (
                "Connected to Colab, but no compatible remote tool was found for "
                "'read_cell' or 'list_cells'."
            )

        result = await self.proxy_mcp_client.call_tool(remote_tool.name, remote_args)
        text = _extract_text_result(result)
        parsed = _try_parse_json_text(text)
        if parsed is None:
            return (
                "No direct remote 'read_cell' tool was found, so this is the raw "
                "fallback output from 'list_cells':\n"
                f"{text}"
            )

        cells = parsed.get("cells") if isinstance(parsed, dict) else parsed
        if not isinstance(cells, list):
            return text

        requested_id = provided_args.get("cellId")
        if requested_id:
            for cell in cells:
                if not isinstance(cell, dict):
                    continue
                if requested_id in {
                    cell.get("cellId"),
                    cell.get("cell_id"),
                    cell.get("id"),
                }:
                    return json.dumps(cell, ensure_ascii=True, indent=2)

        requested_index = provided_args.get("cellIndex")
        if isinstance(requested_index, int) and 0 <= requested_index < len(cells):
            return json.dumps(cells[requested_index], ensure_ascii=True, indent=2)

        return text

    async def describe_remote_tools(self) -> str:
        if not self.is_connected() or self.proxy_mcp_client is None:
            return NOT_CONNECTED_MSG

        tools = await self.proxy_mcp_client.list_tools()
        if not tools:
            return "Connected to Colab, but the browser-side MCP did not report any tools."

        lines = []
        for tool in tools:
            prop_names = sorted(_tool_property_names(tool))
            required_names = sorted(_tool_required_names(tool))
            line = tool.name
            if prop_names:
                line += f" | params: {', '.join(prop_names)}"
            if required_names:
                line += f" | required: {', '.join(required_names)}"
            lines.append(line)
        return "\n".join(lines)

    async def _resolve_remote_tool_call(
        self, local_tool_name: str, provided_args: dict[str, object]
    ):
        if self.proxy_mcp_client is None:
            return None, {}

        tools = await self.proxy_mcp_client.list_tools()
        candidates = REMOTE_TOOL_CANDIDATES.get(local_tool_name, (local_tool_name,))
        first_candidate = None
        for candidate_name in candidates:
            remote_tool = next((tool for tool in tools if tool.name == candidate_name), None)
            if remote_tool is None:
                continue
            translated_args = self._translate_tool_args(
                local_tool_name, remote_tool, provided_args
            )
            required_names = _tool_required_names(remote_tool)
            if required_names.issubset(set(translated_args)):
                return remote_tool, translated_args
            if first_candidate is None:
                first_candidate = (remote_tool, translated_args)

        if first_candidate is not None:
            return first_candidate
        return None, {}

    def _translate_tool_args(
        self, local_tool_name: str, remote_tool, provided_args: dict[str, object]
    ) -> dict[str, object]:
        remote_property_names = _tool_property_names(remote_tool)
        if not remote_property_names:
            return {
                key: value for key, value in provided_args.items() if value is not None
            }

        translated_args: dict[str, object] = {}
        for remote_name in remote_property_names:
            value = _first_present(
                provided_args,
                ARG_NAME_CANDIDATES.get(remote_name, (remote_name,)),
            )
            if value is not None:
                translated_args[remote_name] = value

        if translated_args:
            return translated_args

        # Fall back to local-name-based mapping when the remote schema uses different
        # field names but exposes a small argument surface.
        if local_tool_name == "add_code_cell":
            if "code" in remote_property_names:
                translated_args["code"] = provided_args.get("code", "")
            elif "content" in remote_property_names:
                translated_args["content"] = provided_args.get("code", "")
            if "language" in remote_property_names:
                translated_args["language"] = provided_args.get("language", "python")
        elif local_tool_name == "add_text_cell":
            if "content" in remote_property_names:
                translated_args["content"] = provided_args.get("content", "")
            elif "text" in remote_property_names:
                translated_args["text"] = provided_args.get("content", "")
        elif local_tool_name == "execute_cell":
            if "cellId" in remote_property_names and provided_args.get("cellId"):
                translated_args["cellId"] = provided_args.get("cellId", "")
            elif "cell_id" in remote_property_names and provided_args.get("cellId"):
                translated_args["cell_id"] = provided_args.get("cellId", "")
            elif "id" in remote_property_names and provided_args.get("cellId"):
                translated_args["id"] = provided_args.get("cellId", "")
            for candidate in ("cellIndex", "index", "position"):
                if candidate in remote_property_names:
                    translated_args[candidate] = provided_args.get("cellIndex", 0)
                    break
        elif local_tool_name == "update_cell":
            for candidate in ("cellId", "cell_id", "id"):
                if candidate in remote_property_names:
                    translated_args[candidate] = provided_args.get("cellId", "")
                    break
            for candidate in ("content", "text", "source"):
                if candidate in remote_property_names:
                    translated_args[candidate] = provided_args.get("content", "")
                    break
        elif local_tool_name in {"read_cell", "delete_cell"}:
            if "cellId" in remote_property_names and provided_args.get("cellId"):
                translated_args["cellId"] = provided_args.get("cellId", "")
            elif "cell_id" in remote_property_names and provided_args.get("cellId"):
                translated_args["cell_id"] = provided_args.get("cellId", "")
            elif "id" in remote_property_names and provided_args.get("cellId"):
                translated_args["id"] = provided_args.get("cellId", "")
            for candidate in ("cellIndex", "index", "position"):
                if candidate in remote_property_names:
                    translated_args[candidate] = provided_args.get("cellIndex", 0)
                    break

        return translated_args

    async def _start_proxy_client(self):
        # blocks until a websocket connection is made successfully
        self.proxy_mcp_client = await self._exit_stack.enter_async_context(
            Client(ColabTransport(self.wss))
        )

    async def __aenter__(self):
        self._start_task = asyncio.create_task(self._start_proxy_client())
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._start_task:
            self._start_task.cancel()
        await self._exit_stack.aclose()


class ColabProxyMiddleware(Middleware):
    def __init__(self, proxy_client: ColabProxyClient):
        self.proxy_client = proxy_client
        self.last_message_connected = self.proxy_client.is_connected()

    async def on_message(self, context: MiddlewareContext, call_next):
        """
        Check for a change to Colab session connectivity on any communication with this MCP server and
        notify the client when the connectivity status has changed.
        """
        context.fastmcp_context.set_state(
            FE_CONNECTED_KEY, self.proxy_client.is_connected()
        )
        context.fastmcp_context.set_state(PROXY_TOKEN_KEY, self.proxy_client.wss.token)
        context.fastmcp_context.set_state(PROXY_PORT_KEY, self.proxy_client.wss.port)

        result = await call_next(context)

        connected = self.proxy_client.is_connected()
        connection_state_changed = connected != self.last_message_connected
        self.last_message_connected = connected
        if connection_state_changed:
            await context.fastmcp_context.send_tool_list_changed()

        return result

    async def on_call_tool(self, context, call_next):
        result = await call_next(context)
        if context.message.name != INJECTED_TOOL_NAME:
            return result
        if self.proxy_client.is_connected():
            return result
        # if the tool call was for open_colab_browser_connection and there is no existing connection, try to await full connection
        await context.fastmcp_context.report_progress(
            progress=1, total=3, message="The user is not connected to the Colab UI"
        )
        await context.fastmcp_context.report_progress(
            progress=2,
            total=3,
            message="Waiting for user to connect in Colab - will wait for 60s",
        )
        await self.proxy_client.await_proxy_connection()
        if self.proxy_client.is_connected():
            await context.fastmcp_context.report_progress(
                progress=3, total=3, message="The Colab UI is successfully connected!"
            )
            return ToolResult(
                content=[TextContent(type="text", text="true")],
                structured_content={"result": True},
            )
        else:
            await context.fastmcp_context.report_progress(
                progress=3,
                total=3,
                message="Timeout while waiting for the user to connect.",
            )
            return ToolResult(
                content=[TextContent(type="text", text="false")],
                structured_content={"result": False},
            )


async def check_session_proxy_tool_fn(ctx: Context = CurrentContext()) -> bool:
    fe_connected = ctx.get_state(FE_CONNECTED_KEY)
    token = ctx.get_state(PROXY_TOKEN_KEY)
    port = ctx.get_state(PROXY_PORT_KEY)
    if fe_connected:
        return True
    webbrowser.open_new(
        f"{COLAB}{SCRATCH_PATH}#mcpProxyToken={token}&mcpProxyPort={port}"
    )
    return False


check_session_proxy_tool = Tool.from_function(
    fn=check_session_proxy_tool_fn,
    name=INJECTED_TOOL_NAME,
    description="Opens a connection to a Google Colab browser session and unlocks notebook editing tools. Returns a boolean representing whether the connection attempt succeeded",
)


class ColabSessionProxy:
    def __init__(self):
        self._exit_stack = AsyncExitStack()
        self.proxy_server: FastMCPProxy | None = None
        # list order matters, see: https://gofastmcp.com/servers/middleware#multiple-middleware
        self.middleware: list[Middleware] = []
        self.wss: ColabWebSocketServer | None = None

    async def start_proxy_server(self):
        self.wss = await self._exit_stack.enter_async_context(ColabWebSocketServer())
        proxy_client = await self._exit_stack.enter_async_context(
            ColabProxyClient(self.wss)
        )
        self.proxy_server = FastMCPProxy(
            client_factory=proxy_client.client_factory,
            instructions="Connects to a user's Google Colab session in a browser and allows for interactions with their Google Colab notebook",
        )
        # ColabProxyMiddleware must be first because it sets the fe_connected state
        self.middleware.append(ColabProxyMiddleware(proxy_client))
        self.middleware.append(
            ToolInjectionMiddleware(tools=[check_session_proxy_tool])
        )

    async def cleanup(self):
        await self._exit_stack.aclose()
