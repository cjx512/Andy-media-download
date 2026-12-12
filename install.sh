#!/usr/bin/env bash
# 一键把本 Skill 安装到智能体的 skills 目录。
# 用法：
#   bash install.sh                          # 用户级
#   bash install.sh --project /path/to/ws     # 项目级
set -euo pipefail

SKILL_SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_NAME="andy-media-download"
MODE="user"
PROJECT_PATH=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --project)
      MODE="project"
      PROJECT_PATH="${2:-}"
      [[ -n "$PROJECT_PATH" ]] || { echo "ERROR: --project 后需给出工作区路径" >&2; exit 1; }
      shift 2
      ;;
    -h|--help)
      echo "Usage: bash install.sh [--project /path/to/workspace]"
      exit 0
      ;;
    *)
      echo "ERROR: 未知参数 $1" >&2
      exit 1
      ;;
  esac
done

# 目标目录列表：命中已存在的父目录即装到那里
if [[ "$MODE" == "project" ]]; then
  TARGETS=("$PROJECT_PATH/.workbuddy/skills/$SKILL_NAME"
           "$PROJECT_PATH/.claude/skills/$SKILL_NAME")
else
  TARGETS=("$HOME/.workbuddy/skills/$SKILL_NAME"
           "$HOME/.claude/skills/$SKILL_NAME")
fi

TARGET=""
for t in "${TARGETS[@]}"; do
  parent="$(dirname "$t")"
  if [[ -d "$parent" ]]; then
    TARGET="$t"
    break
  fi
done

# 都没有就默认装到 WorkBuddy 用户级目录
if [[ -z "$TARGET" ]]; then
  TARGET="${TARGETS[0]}"
fi

mkdir -p "$(dirname "$TARGET")"

if [[ -e "$TARGET" ]]; then
  echo "SKILL_ALREADY_EXISTS: $TARGET"
  echo "如需更新，请删除该目录后重跑，或手动同步。"
  exit 0
fi

cp -R "$SKILL_SRC" "$TARGET"

# 校验 SKILL.md frontmatter 是否合规
if ! head -n 1 "$TARGET/SKILL.md" | grep -q '^---$'; then
  echo "WARN: SKILL.md 缺少 frontmatter，安装可能不被识别" >&2
fi

echo "INSTALLED: $TARGET"
echo "重启智能体会话后即可使用。"
