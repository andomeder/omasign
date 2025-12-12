#!/bin/bash

# This script generates the user configuration from the repository template
# and links it to the main Hyprland config.
# It also injects Waybar modules safely.

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

PROJECT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"

# --- Hyprland Configuration ---
printf "${YELLOW}--- Setting up OmaSign Hyprland Config ---${NC}\n"
TEMPLATE_FILE="$PROJECT_DIR/configs/hypr/omasign.conf"
TARGET_FILE="$HOME/.config/hypr/omasign.conf"
MAIN_HYPR_CONF="$HOME/.config/hypr/hyprland.conf"

if [ ! -f "$TEMPLATE_FILE" ]; then
    printf "${RED}Error: Template file not found at $TEMPLATE_FILE${NC}\n"
else
    mkdir -p "$(dirname "$TARGET_FILE")"
    sed "s|{{PROJECT_DIR}}|$PROJECT_DIR|g" "$TEMPLATE_FILE" > "$TARGET_FILE"
    printf "  ${GREEN}✓ Updated ${TARGET_FILE}${NC}\n"

    if [ -f "$MAIN_HYPR_CONF" ]; then
        SOURCE_LINE="source = $TARGET_FILE"
        if grep -qF "$SOURCE_LINE" "$MAIN_HYPR_CONF"; then
            printf "  ${GREEN}✓ Hyprland check passed (already sourced)${NC}\n"
        else
            printf "\n# --- OmaSign ---\n%s\n" "$SOURCE_LINE" >> "$MAIN_HYPR_CONF"
            printf "  ${GREEN}✓ Appended source to ${MAIN_HYPR_CONF}${NC}\n"
        fi
    else
        printf "  ${YELLOW}⚠ Warning: ${MAIN_HYPR_CONF} not found.${NC}\n"
    fi
fi

# --- Waybar Configuration ---
printf "${YELLOW}--- Setting up OmaSign Waybar Config ---${NC}\n"
WAYBAR_CONFIG="$HOME/.config/waybar/config.jsonc"
WAYBAR_STYLE="$HOME/.config/waybar/style.css"
MODULE_TEMPLATE="$PROJECT_DIR/configs/waybar/module.jsonc"
STYLE_TEMPLATE="$PROJECT_DIR/configs/waybar/style.css"

if [ -f "$WAYBAR_CONFIG" ] && [ -f "$MODULE_TEMPLATE" ]; then
    # Use python to safely inject the JSON
    python3 -c "
import json, sys, re, os

# Read config
try:
    with open('$WAYBAR_CONFIG', 'r') as f:
        lines = f.readlines()
except Exception as e:
    print(f'  ⚠ Skipped JSON injection: Could not read {WAYBAR_CONFIG} ({e})')
    sys.exit(0)

raw_content = ''.join(lines)
if 'custom/omasign-captions' in raw_content:
    print('  ✓ Waybar config check passed (already present)')
    sys.exit(0)

# Load the raw text of the module definition
with open('$MODULE_TEMPLATE', 'r') as f:
    module_def_text = f.read().rstrip()
    if module_def_text.endswith(','): module_def_text = module_def_text[:-1]

new_lines = []
module_inserted = False
def_inserted = False

for line in lines:
    new_lines.append(line)
    # Inject into array
    if 'custom/cava' in line and not module_inserted:
        # Determine indentation
        indent = line[:len(line) - len(line.lstrip())]
        new_lines.append(f'{indent}\"custom/omasign-captions\",\n')
        module_inserted = True

# Inject definition at the end (before last })
# We search backwards for the last }
if module_inserted:
    for i in range(len(new_lines) - 1, -1, -1):
        if '}' in new_lines[i]:
            new_lines.insert(i, module_def_text + \",\n\")
            def_inserted = True
            break

    if module_inserted and def_inserted:
        with open('$WAYBAR_CONFIG', 'w') as f:
            f.writelines(new_lines)
        print('  ✓ Patched config.jsonc safely (preserved comments)')
    else:
        print('  ⚠ Could not safely patch file text. Please add manually.')
else:
     print('  ⚠ custom/cava not found in config.jsonc. Skipping injection.')

"
else
    printf "  ${YELLOW}⚠ Skipping Waybar config (files not found)${NC}\n"
fi

if [ -f "$WAYBAR_STYLE" ] && [ -f "$STYLE_TEMPLATE" ]; then
    if grep -q "custom-omasign-captions" "$WAYBAR_STYLE"; then
         printf "  ${GREEN}✓ Waybar style check passed (already present)${NC}\n"
    else
         printf "\n/* --- OmaSign Captions --- */\n" >> "$WAYBAR_STYLE"
         cat "$STYLE_TEMPLATE" >> "$WAYBAR_STYLE"
         printf "  ${GREEN}✓ Appended style to ${WAYBAR_STYLE}${NC}\n"
    fi
fi

# --- Finalize ---
chmod +x "$PROJECT_DIR"/scripts/*.sh
printf "  ${GREEN}✓ Scripts made executable${NC}\n"
