# Codex Colab MCP

A Codex-friendly fork of `googlecolab/colab-mcp` for bridging your local agent to a
Colab session in the browser.

This fork keeps the Colab notebook tools visible to Codex clients that do not reliably
refresh dynamic MCP tool lists after connection, and it adds a stable wrapper layer for
the most useful notebook actions.

Suggested repository name for publishing this fork:

- `codex-colab-mcp`

## Why this fork exists

The upstream Colab MCP server relies on dynamic `tools/list_changed` refresh after
`open_colab_browser_connection`. In Codex, that can lead to one of two failure modes:

- the notebook tools never appear after connect
- the visible tool signatures drift from the live browser-side tool signatures

This fork works around that by:

- pre-registering stable notebook tools at startup
- keeping those wrapper tools exposed before and after connection
- forwarding calls to the live browser-side Colab tools when connected
- selecting the first schema-compatible backend tool instead of the first name match
- adding Codex-friendly fallbacks such as `read_cell -> list_cells`

## Exposed tools

This fork exposes a stable surface for Codex sessions:

- `open_colab_browser_connection`
- `add_code_cell`
- `add_text_cell`
- `update_cell`
- `execute_cell`
- `list_cells`
- `read_cell`
- `delete_cell`
- `inspect_colab_tools`

# Supported Clients
This fork is primarily aimed at Codex clients running locally on your device.

It should also work in clients that already support `notifications/tools/list_changed`,
but the main purpose of this fork is to make the Colab MCP flow more robust in Codex.

Popular clients that fit these criteria include:
- Codex
- Gemini CLI
- Claude Code
- Windsurf


# Setup

- Install `uv` (`pip install uv`)
- Configure Codex to use this fork.

## Codex config using a published GitHub fork

If you publish this repository as `https://github.com/<your-user>/codex-colab-mcp`,
use:

```toml
[mcp_servers.colab_mcp]
command = "uvx"
args = ["git+https://github.com/<your-user>/codex-colab-mcp"]
timeout = 30000
```

## Codex config using a local checkout

```toml
[mcp_servers.colab_mcp]
command = "uv"
args = ["run", "colab-mcp"]
cwd = "/path/to/codex-colab-mcp"
timeout = 30000
```

## Generic MCP-style config

```
...
  "mcpServers": {
    "colab-mcp": {
      "command": "uvx",
      "args": ["git+https://github.com/<your-user>/codex-colab-mcp"],
      "timeout": 30000
    }
  }
...
```

(If you have a non-standard default package index (**Googlers**), you may also need to add `--index https://pypi.org/simple`)

# What changed from upstream

The main changes live in `src/colab_mcp/session.py`:

- startup registration of stable notebook tools
- stable tool exposure before and after browser connection
- runtime forwarding into browser-side Colab tools
- schema-aware remote tool selection
- fallback `read_cell` support through `list_cells`
- `inspect_colab_tools` for debugging live browser-side tool signatures

# Issues & Discussions

We are using GitHub [discussions](https://github.com/googlecolab/colab-mcp/discussions) as the
place for issue discussion and feature requests. As discussions mature into action items, we
will add those items as issues. This helps us ensure that issues in the issue tracker are
well-understood, deduplicated, and actionable. For these reasons, **please do <u>NOT</u> open
issues directly.** 

# Contributing 
We unfortunately don't have the bandwidth to support review of external contributions, and we 
don't want user PRs to languish, so we aren't accepting any external contributions right now.

If you have a great idea or pain point, we would love to hear about it on our 
[discussions](https://github.com/googlecolab/colab-mcp/discussions) page - the preferred place 
for issue discussion and feature requests.

# Internal - For Colab Developers

### Prerequisites

- `uv` is required (`pip install uv`)
- Configure git hooks to run repo presubmits

```shell
git config core.hooksPath .githooks
```

### Gemini CLI setup

```
...
  "mcpServers": {
    "colab-mcp": {
      "command": "uv",
      "args": ["run", "colab-mcp"],
      "cwd": "/path/to/github/colab-mcp",
      "timeout": 30000
    }
  }
...
```
