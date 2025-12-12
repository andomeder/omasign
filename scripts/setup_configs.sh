#!/bin/bash

# This script generates the user configuration from the repository template
# and links it to the main Hyprland config.

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

PROJECT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
TEMPLATE_FILE="$PROJECT_DIR/configs/hypr/omasign.conf"
TARGET_FILE="$HOME/.config/hypr/omasign.conf"
MAIN_HYPR_CONF="$HOME/.config/hypr/hyprland.conf"

printf "${YELLOW}--- Setting up OmaSign Configuration ---${NC}\n"

# 1. Process the template and create the target file
if [ ! -f "$TEMPLATE_FILE" ]; then
    printf "${RED}Error: Template file not found at $TEMPLATE_FILE${NC}\n"
    exit 1
fi

printf "Generating configuration from template...\n"

# Ensure directory exists
mkdir -p "$(dirname "$TARGET_FILE")"

# Replace {{PROJECT_DIR}} with the actual path
sed "s|{{PROJECT_DIR}}|$PROJECT_DIR|g" "$TEMPLATE_FILE" > "$TARGET_FILE"

printf "  ${GREEN}✓ Updated ${TARGET_FILE}${NC}\n"

# 2. Source this file in hyprland.conf if not already present
if [ -f "$MAIN_HYPR_CONF" ]; then
    SOURCE_LINE="source = $TARGET_FILE"
    
    if grep -qF "$SOURCE_LINE" "$MAIN_HYPR_CONF"; then
        # Quiet success if already there
        printf "  ${GREEN}✓ Configuration check passed (already sourced)${NC}\n"
    else
        printf "\n# --- OmaSign ---\n%s\n" "$SOURCE_LINE" >> "$MAIN_HYPR_CONF"
        printf "  ${GREEN}✓ Appended source to ${MAIN_HYPR_CONF}${NC}\n"
    fi
else
    printf "  ${YELLOW}⚠ Warning: ${MAIN_HYPR_CONF} not found. Please add 'source = $TARGET_FILE' manually.${NC}\n"
fi

# 3. Ensure scripts are executable
chmod +x "$PROJECT_DIR"/scripts/*.sh
printf "  ${GREEN}✓ Scripts made executable${NC}\n"
