#!/bin/bash
# Test script for OmaSign desktop entry and launcher

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

PROJECT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"

echo -e "${YELLOW}=== OmaSign Desktop Entry Test ===${NC}\n"

# Test 1: Check if binary exists
echo -e "${YELLOW}[1/5] Checking if control hub binary exists...${NC}"
if [ -f "$PROJECT_DIR/control/sign_control/target/release/sign_control" ]; then
    echo -e "${GREEN}✓ Binary found${NC}"
else
    echo -e "${RED}✗ Binary not found. Run: make build-rust${NC}"
    exit 1
fi

# Test 2: Check if launcher script exists
echo -e "${YELLOW}[2/5] Checking launcher script...${NC}"
if [ -f "$PROJECT_DIR/scripts/launch_control.sh" ]; then
    echo -e "${GREEN}✓ Launcher script exists${NC}"
    if [ -x "$PROJECT_DIR/scripts/launch_control.sh" ]; then
        echo -e "${GREEN}✓ Launcher script is executable${NC}"
    else
        echo -e "${RED}✗ Launcher script is not executable${NC}"
        chmod +x "$PROJECT_DIR/scripts/launch_control.sh"
        echo -e "${GREEN}✓ Fixed permissions${NC}"
    fi
else
    echo -e "${RED}✗ Launcher script not found${NC}"
    exit 1
fi

# Test 3: Check if desktop entry exists
echo -e "${YELLOW}[3/5] Checking desktop entry...${NC}"
if [ -f "$HOME/.local/share/applications/omasign-control.desktop" ]; then
    echo -e "${GREEN}✓ Desktop entry exists${NC}"
else
    echo -e "${RED}✗ Desktop entry not found. Run: make install-desktop${NC}"
    exit 1
fi

# Test 4: Validate desktop entry
echo -e "${YELLOW}[4/5] Validating desktop entry...${NC}"
if command -v desktop-file-validate &> /dev/null; then
    if desktop-file-validate "$HOME/.local/share/applications/omasign-control.desktop" 2>&1; then
        echo -e "${GREEN}✓ Desktop entry is valid${NC}"
    else
        echo -e "${YELLOW}⚠ Desktop entry has warnings (may still work)${NC}"
    fi
else
    echo -e "${YELLOW}⚠ desktop-file-validate not found, skipping validation${NC}"
fi

# Test 5: Check if entry is visible
echo -e "${YELLOW}[5/5] Checking if entry is visible to system...${NC}"
if command -v gtk-launch &> /dev/null; then
    if gtk-launch --help &> /dev/null; then
        echo -e "${GREEN}✓ gtk-launch is available${NC}"
        echo -e "${YELLOW}Testing with: gtk-launch omasign-control${NC}"
        echo -e "${YELLOW}This will actually launch the app. Press Ctrl+C to cancel, or Enter to test...${NC}"
        read -r
        
        # Try to launch
        gtk-launch omasign-control 2>&1 &
        LAUNCH_PID=$!
        
        sleep 2
        
        if ps -p $LAUNCH_PID > /dev/null 2>&1; then
            echo -e "${GREEN}✓ Application launched successfully!${NC}"
            echo -e "${YELLOW}Check if the control hub window appeared${NC}"
        else
            echo -e "${RED}✗ Application exited immediately. Check for errors above.${NC}"
        fi
    fi
else
    echo -e "${YELLOW}⚠ gtk-launch not found${NC}"
fi

echo -e "\n${GREEN}=== Test Summary ===${NC}"
echo -e "Desktop entry location: $HOME/.local/share/applications/omasign-control.desktop"
echo -e "Launcher script: $PROJECT_DIR/scripts/launch_control.sh"
echo -e "Binary: $PROJECT_DIR/control/sign_control/target/release/sign_control"
echo -e "\n${YELLOW}Try launching from your application menu (Walker, Rofi, etc.)${NC}"
echo -e "${YELLOW}Or run: gtk-launch omasign-control${NC}"
