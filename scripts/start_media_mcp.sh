#!/usr/bin/env bash
# Bony Tools MCP (:36850) — 全量 LangChain 工具，供 DeepSeek Harness / Hermes 调用
# 与 start_local.sh / start_with_tunnel.sh 共用
# Backend lifespan 会通过 mcp_managed 恢复 ai_media_agent，勿重复启动。
# 依赖: PYTHON_EXEC, PROJECT_DIR, port_free, log, info, ok, warn, sep, check_pid

start_media_mcp_server() {
    if [ "${START_MEDIA_MCP:-1}" != "1" ]; then
        return 0
    fi

    local mcp_port="${BONY_TOOLS_MCP_PORT:-${MEDIA_MCP_PORT:-36850}}"

    sep
    info "启动 Bony Tools MCP Server (:${mcp_port})..."
    MEDIA_MCP_LOG="$PROJECT_DIR/logs/media_mcp.log"

    _media_mcp_pid_on_port() {
        lsof -ti:"$mcp_port" 2>/dev/null | head -1
    }

    if ! port_free "$mcp_port"; then
        _existing="$(_media_mcp_pid_on_port)"
        if [ -n "$_existing" ]; then
            ok "Bony Tools MCP 已在运行 (pid ${_existing}，通常由 Backend MCP 托管恢复)"
            MEDIA_MCP_PID="$_existing"
            return 0
        fi
        warn "  端口 ${mcp_port} 被占用，尝试强制释放..."
        lsof -ti:"$mcp_port" | xargs kill -9 2>/dev/null || true
        pkill -9 -f "services.bony_tools_mcp_server" 2>/dev/null || true
        pkill -9 -f "services.media_mcp_server" 2>/dev/null || true
        sleep 1
    fi

    if ! port_free "$mcp_port"; then
        _existing="$(_media_mcp_pid_on_port)"
        if [ -n "$_existing" ]; then
            ok "Bony Tools MCP 已在运行 (pid $_existing)"
            MEDIA_MCP_PID="$_existing"
            return 0
        fi
        warn "  端口 ${mcp_port} 仍被占用，跳过 MCP 启动"
        return 1
    fi

    cd "$PROJECT_DIR/backend"
    export MEDIA_MCP_PORT="$mcp_port"
    export BONY_TOOLS_MCP_PORT="$mcp_port"
    export MEDIA_MCP_HOST=127.0.0.1
    export BONY_TOOLS_MCP_HOST=127.0.0.1
    # Prefer full tools surface; media_mcp_server remains a thin alias.
    "$PYTHON_EXEC" -m services.bony_tools_mcp_server > "$MEDIA_MCP_LOG" 2>&1 &
    MEDIA_MCP_PID=$!
    log "  Bony Tools MCP 进程启动 (pid $MEDIA_MCP_PID)"
    cd "$PROJECT_DIR"
    sleep 1
    check_pid "$MEDIA_MCP_PID" "Bony Tools MCP" || true
    return 0
}
