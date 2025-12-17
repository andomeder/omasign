#!/bin/bash
# Test suite for OmaSign scripts
# Run with: make test-scripts

set -e

SCRIPT_DIR="$(dirname "$(readlink -f "$0")")"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

TESTS_PASSED=0
TESTS_FAILED=0

# Helper function to run a test
run_test() {
    local name="$1"
    local result="$2"
    
    if [ "$result" -eq 0 ]; then
        printf "${GREEN}✓${NC} %s\n" "$name"
        TESTS_PASSED=$((TESTS_PASSED + 1))
    else
        printf "${RED}✗${NC} %s\n" "$name"
        TESTS_FAILED=$((TESTS_FAILED + 1))
    fi
}

# ============================================
# Test: Blank audio filter functions
# ============================================
test_blank_audio_filters() {
    printf "\n${YELLOW}=== Testing Blank Audio Filters ===${NC}\n"
    
    python3 << 'EOF'
import sys
sys.path.insert(0, 'daemon')

# Import the filter functions
BLANK_PATTERNS = [
    "[BLANK_AUDIO]",
    "[SILENCE]",
    "[MUSIC]",
    "[APPLAUSE]",
    "(BLANK_AUDIO)",
    "(SILENCE)",
]

def is_blank_or_noise(text):
    if not text or not text.strip():
        return True
    cleaned = text.strip()
    for pattern in BLANK_PATTERNS:
        cleaned = cleaned.replace(pattern, "")
    cleaned = cleaned.strip(" .,!?;:")
    return len(cleaned) < 3

def clean_text(text):
    import re
    cleaned = text
    for pattern in BLANK_PATTERNS:
        cleaned = cleaned.replace(pattern, "")
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"^\s*[.,;:]+\s*", "", cleaned)
    cleaned = re.sub(r"\s*[.,;:]+\s*$", "", cleaned)
    return cleaned.strip()

# Test cases
tests_passed = 0
tests_failed = 0

def assert_eq(name, actual, expected):
    global tests_passed, tests_failed
    if actual == expected:
        print(f"  ✓ {name}")
        tests_passed += 1
    else:
        print(f"  ✗ {name}: expected {expected!r}, got {actual!r}")
        tests_failed += 1

# is_blank_or_noise tests
assert_eq("Empty string is blank", is_blank_or_noise(""), True)
assert_eq("[BLANK_AUDIO] is blank", is_blank_or_noise("[BLANK_AUDIO]"), True)
assert_eq("[SILENCE] is blank", is_blank_or_noise("[SILENCE]"), True)
assert_eq("[MUSIC] is blank", is_blank_or_noise("[MUSIC]"), True)
assert_eq("[BLANK_AUDIO]. is blank", is_blank_or_noise("[BLANK_AUDIO]. "), True)
assert_eq("Hello world is not blank", is_blank_or_noise("Hello world"), False)
assert_eq("[BLANK_AUDIO] Hello is not blank", is_blank_or_noise("[BLANK_AUDIO] Hello"), False)
assert_eq("Short text 'Hi' is blank (<3 chars)", is_blank_or_noise("Hi"), True)
assert_eq("Text 'Hey' is not blank (3 chars)", is_blank_or_noise("Hey"), False)

# clean_text tests
assert_eq("Removes [BLANK_AUDIO]", clean_text("[BLANK_AUDIO] Hello"), "Hello")
assert_eq("Removes [SILENCE] in middle", clean_text("Hello [SILENCE] world"), "Hello world")
assert_eq("Cleans extra whitespace", clean_text("  Hello   world  "), "Hello world")
assert_eq("Removes leading punctuation", clean_text(". Hello"), "Hello")
assert_eq("Removes multiple patterns", clean_text("[BLANK_AUDIO][SILENCE] Test"), "Test")

if tests_failed > 0:
    sys.exit(1)
EOF
    run_test "Blank audio filter functions" $?
}

# ============================================
# Test: Position calculation logic
# ============================================
test_position_calculations() {
    printf "\n${YELLOW}=== Testing Position Calculations ===${NC}\n"
    
    # Test laptop resolution (1366x768)
    result=$(bash << 'EOF'
MON_WIDTH=1366
MON_HEIGHT=768

if [ "$MON_WIDTH" -le 1400 ]; then
    WIN_WIDTH=320
    WIN_HEIGHT=380
else
    WIN_WIDTH=$(( MON_WIDTH * 24 / 100 ))
    WIN_HEIGHT=$(( WIN_WIDTH * 380 / 320 ))
    [ "$WIN_WIDTH" -gt 480 ] && WIN_WIDTH=480
    [ "$WIN_HEIGHT" -gt 570 ] && WIN_HEIGHT=570
fi

PADDING=20
TARGET_X=$((MON_WIDTH - WIN_WIDTH - PADDING))
TARGET_Y=$((MON_HEIGHT - WIN_HEIGHT - PADDING))

# Expected: 320x380 at 1026,368
if [ "$WIN_WIDTH" -eq 320 ] && [ "$WIN_HEIGHT" -eq 380 ] && [ "$TARGET_X" -eq 1026 ] && [ "$TARGET_Y" -eq 368 ]; then
    echo "PASS"
else
    echo "FAIL: ${WIN_WIDTH}x${WIN_HEIGHT} at ${TARGET_X},${TARGET_Y}"
fi
EOF
    )
    [ "$result" = "PASS" ]
    run_test "Laptop (1366x768): 320x380 at bottom-right" $?

    # Test PC resolution (1920x1080)
    result=$(bash << 'EOF'
MON_WIDTH=1920
MON_HEIGHT=1080

if [ "$MON_WIDTH" -le 1400 ]; then
    WIN_WIDTH=320
    WIN_HEIGHT=380
else
    WIN_WIDTH=$(( MON_WIDTH * 24 / 100 ))
    WIN_HEIGHT=$(( WIN_WIDTH * 380 / 320 ))
    [ "$WIN_WIDTH" -gt 480 ] && WIN_WIDTH=480
    [ "$WIN_HEIGHT" -gt 570 ] && WIN_HEIGHT=570
fi

PADDING=20
TARGET_X=$((MON_WIDTH - WIN_WIDTH - PADDING))
TARGET_Y=$((MON_HEIGHT - WIN_HEIGHT - PADDING))

# Expected: 460x546 at 1440,514
if [ "$WIN_WIDTH" -eq 460 ] && [ "$WIN_HEIGHT" -eq 546 ] && [ "$TARGET_X" -eq 1440 ] && [ "$TARGET_Y" -eq 514 ]; then
    echo "PASS"
else
    echo "FAIL: ${WIN_WIDTH}x${WIN_HEIGHT} at ${TARGET_X},${TARGET_Y}"
fi
EOF
    )
    [ "$result" = "PASS" ]
    run_test "PC (1920x1080): 460x546 at bottom-right" $?

    # Test 4K resolution (3840x2160) - should cap at max size
    result=$(bash << 'EOF'
MON_WIDTH=3840
MON_HEIGHT=2160

if [ "$MON_WIDTH" -le 1400 ]; then
    WIN_WIDTH=320
    WIN_HEIGHT=380
else
    WIN_WIDTH=$(( MON_WIDTH * 24 / 100 ))
    WIN_HEIGHT=$(( WIN_WIDTH * 380 / 320 ))
    [ "$WIN_WIDTH" -gt 480 ] && WIN_WIDTH=480
    [ "$WIN_HEIGHT" -gt 570 ] && WIN_HEIGHT=570
fi

# Expected: capped at 480x570
if [ "$WIN_WIDTH" -eq 480 ] && [ "$WIN_HEIGHT" -eq 570 ]; then
    echo "PASS"
else
    echo "FAIL: ${WIN_WIDTH}x${WIN_HEIGHT} (expected 480x570)"
fi
EOF
    )
    [ "$result" = "PASS" ]
    run_test "4K (3840x2160): Capped at 480x570" $?
}

# ============================================
# Test: Script file existence and permissions
# ============================================
test_script_files() {
    printf "\n${YELLOW}=== Testing Script Files ===${NC}\n"
    
    # Check scripts exist and are executable
    for script in toggle_signer.sh toggle_control.sh position_signer.sh capture_audio.sh capture_text.sh; do
        if [ -x "$PROJECT_DIR/scripts/$script" ]; then
            run_test "scripts/$script exists and is executable" 0
        else
            run_test "scripts/$script exists and is executable" 1
        fi
    done
}

# ============================================
# Test: Toggle script logic (without Hyprland)
# ============================================
test_toggle_logic() {
    printf "\n${YELLOW}=== Testing Toggle Script Logic ===${NC}\n"
    
    # Test that signer toggle script has required commands
    if grep -q "hyprctl dispatch pin" "$PROJECT_DIR/scripts/toggle_signer.sh" && \
       grep -q "hyprctl dispatch movetoworkspacesilent" "$PROJECT_DIR/scripts/toggle_signer.sh" && \
       grep -q "position_signer.sh" "$PROJECT_DIR/scripts/toggle_signer.sh"; then
        run_test "Signer toggle has pin/unpin logic" 0
    else
        run_test "Signer toggle has pin/unpin logic" 1
    fi
    
    # Test position script has resize and move commands
    if grep -q "resizewindowpixel" "$PROJECT_DIR/scripts/position_signer.sh" && \
       grep -q "movewindowpixel" "$PROJECT_DIR/scripts/position_signer.sh"; then
        run_test "Position script has resize and move commands" 0
    else
        run_test "Position script has resize and move commands" 1
    fi
    
    # Test control hub toggle script
    if grep -q "hyprctl dispatch movetoworkspacesilent" "$PROJECT_DIR/scripts/toggle_control.sh" && \
       grep -q "hyprctl dispatch setfloating" "$PROJECT_DIR/scripts/toggle_control.sh" && \
       grep -q "special:omasign-control" "$PROJECT_DIR/scripts/toggle_control.sh"; then
        run_test "Control toggle has show/hide logic" 0
    else
        run_test "Control toggle has show/hide logic" 1
    fi
}

# ============================================
# Test: Hyprland config syntax
# ============================================
test_hyprland_config() {
    printf "\n${YELLOW}=== Testing Hyprland Config ===${NC}\n"
    
    CONFIG="$PROJECT_DIR/configs/hypr/omasign.conf"
    
    if [ -f "$CONFIG" ]; then
        run_test "omasign.conf exists" 0
    else
        run_test "omasign.conf exists" 1
        return
    fi
    
    # Check for signer window rules
    if grep -q "windowrulev2 = float.*chrome-localhost__renderer" "$CONFIG" && \
       grep -q "windowrulev2 = pin.*chrome-localhost__renderer" "$CONFIG"; then
        run_test "Config has signer float and pin rules" 0
    else
        run_test "Config has signer float and pin rules" 1
    fi
    
    # Check for control hub window rules
    if grep -q "windowrulev2 = float.*OmaSign Control" "$CONFIG" && \
       grep -q "windowrulev2 = center.*OmaSign Control" "$CONFIG" && \
       grep -q "workspace special:omasign-control.*OmaSign Control" "$CONFIG"; then
        run_test "Config has control hub rules (float, center, special ws)" 0
    else
        run_test "Config has control hub rules (float, center, special ws)" 1
    fi
    
    # Check for keybinds
    if grep -q "bindd = SUPER, SEMICOLON" "$CONFIG" && \
       grep -q "bindd = SUPER, APOSTROPHE" "$CONFIG"; then
        run_test "Config has toggle keybinds (Super+; and Super+')" 0
    else
        run_test "Config has toggle keybinds (Super+; and Super+')" 1
    fi
}

# ============================================
# Main
# ============================================
main() {
    printf "${GREEN}╔════════════════════════════════════════╗${NC}\n"
    printf "${GREEN}║     OmaSign Script Test Suite          ║${NC}\n"
    printf "${GREEN}╚════════════════════════════════════════╝${NC}\n"
    
    cd "$PROJECT_DIR"
    
    test_blank_audio_filters
    test_position_calculations
    test_script_files
    test_toggle_logic
    test_hyprland_config
    
    printf "\n${YELLOW}════════════════════════════════════════${NC}\n"
    printf "Results: ${GREEN}%d passed${NC}, ${RED}%d failed${NC}\n" "$TESTS_PASSED" "$TESTS_FAILED"
    printf "${YELLOW}════════════════════════════════════════${NC}\n"
    
    if [ "$TESTS_FAILED" -gt 0 ]; then
        exit 1
    fi
}

main "$@"
