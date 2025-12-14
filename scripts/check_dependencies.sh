#!/bin/bash

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

# Required binaries
REQUIRED_TOOLS=("git" "rustc" "cargo" "npm" "ffmpeg" "websocat" "wl-paste" "cmake" "pkg-config" "lspci")
MISSING_TOOLS=()

echo -e "${YELLOW}--- Checking System Dependencies ---${NC}"

# 1. Check for standard tools
for tool in "${REQUIRED_TOOLS[@]}"; do
    if ! command -v "$tool" &> /dev/null; then
        MISSING_TOOLS+=("$tool")
    fi
done

# 2. Check for OpenBLAS (Smart Detection)
NEEDS_OPENBLAS=false
MISSING_OPENBLAS=false

# Helper to check if openblas is installed (Arch-specific mostly, fallback to pkg-config)
check_openblas() {
    if pkg-config --exists openblas 2>/dev/null; then
        return 0
    fi
    if pacman -Qi openblas &>/dev/null; then
        return 0
    fi
    return 1
}

# Detection logic mirroring Makefile
HAS_NVIDIA=$(lspci | grep -i nvidia 2>/dev/null)
HAS_NVCC=$(command -v nvcc 2>/dev/null)
HAS_VULKAN_INFO=$(command -v vulkaninfo 2>/dev/null)
IS_MACOS=$(uname -s | grep Darwin 2>/dev/null)

if [ -n "$HAS_NVIDIA" ] && [ -n "$HAS_NVCC" ]; then
    : # NVIDIA detected, likely don't strictly need BLAS for inference if CUDA works
elif [ -n "$HAS_VULKAN_INFO" ]; then
    VULKAN_SUMMARY=$(vulkaninfo --summary 2>/dev/null)
    # Check for discrete or high-perf integrated
    if echo "$VULKAN_SUMMARY" | grep -q "PHYSICAL_DEVICE_TYPE_DISCRETE_GPU"; then
        : # Discrete GPU
    elif echo "$VULKAN_SUMMARY" | grep -q "PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU" && \
         echo "$VULKAN_SUMMARY" | grep -iE "Arc|Radeon|Iris|Apple"; then
        : # Strong Integrated
    else
        # Weak Vulkan -> Fallback to CPU/BLAS
        NEEDS_OPENBLAS=true
    fi
elif [ -n "$IS_MACOS" ]; then
    : # CoreML
else
    # No accelerator -> Fallback to CPU/BLAS
    NEEDS_OPENBLAS=true
fi

if [ "$NEEDS_OPENBLAS" = true ]; then
    if ! check_openblas; then
        MISSING_OPENBLAS=true
    fi
fi

# 3. Detect Package Manager
PKG_MANAGER=""
INSTALL_CMD=""

if command -v yay &> /dev/null; then
    PKG_MANAGER="yay"
    INSTALL_CMD="yay -S --needed"
elif command -v paru &> /dev/null; then
    PKG_MANAGER="paru"
    INSTALL_CMD="paru -S --needed"
elif command -v pacman &> /dev/null; then
    PKG_MANAGER="pacman"
    INSTALL_CMD="sudo pacman -S --needed"
fi

# 4. Handle Missing Standard Tools
if [ ${#MISSING_TOOLS[@]} -gt 0 ]; then
    echo -e "${RED}✗ Missing standard tools: ${MISSING_TOOLS[*]}${NC}"
    
    if [ -n "$PKG_MANAGER" ]; then
        echo -e "${YELLOW}Install missing tools with $PKG_MANAGER? [y/N]${NC}"
        read -r -n 1 response
        echo
        if [[ "$response" =~ ^[yY]$ ]]; then
            # Map tools to package names if needed (e.g., lspci -> pciutils)
            INSTALL_LIST=()
            for t in "${MISSING_TOOLS[@]}"; do
                case $t in
                    lspci) INSTALL_LIST+=("pciutils") ;;
                    pkg-config) INSTALL_LIST+=("pkgconf") ;;
                    rustc) INSTALL_LIST+=("rust") ;;
                    *) INSTALL_LIST+=("$t") ;;
                esac
            done
            $INSTALL_CMD "${INSTALL_LIST[@]}"
        else
            echo -e "${RED}Aborting. Please install missing dependencies.${NC}"
            exit 1
        fi
    else
        echo -e "${RED}No supported package manager found. Please install: ${MISSING_TOOLS[*]}${NC}"
        exit 1
    fi
fi

# 5. Handle Missing OpenBLAS (Interactive)
if [ "$MISSING_OPENBLAS" = true ]; then
    echo -e "${YELLOW}⚠  No dedicated GPU/Accelerator detected (or weak iGPU).${NC}"
    echo -e "${RED}✗ OpenBLAS is missing. It is HIGHLY recommended for CPU inference performance.${NC}"
    echo -e "${RED}  Without it, the application may crash or run very slowly.${NC}"
    
    if [ -n "$PKG_MANAGER" ]; then
        echo -e "${YELLOW}Install 'openblas' with $PKG_MANAGER? [y/N]${NC}"
        read -r -n 1 response
        echo
        if [[ "$response" =~ ^[yY]$ ]]; then
            $INSTALL_CMD openblas
        else
            echo -e "${YELLOW}Skipping OpenBLAS. Warning: Runtime errors may occur.${NC}"
        fi
    else
        echo -e "${YELLOW}Please install 'openblas' manually for stability.${NC}"
    fi
else
    if [ "$NEEDS_OPENBLAS" = true ]; then
        echo -e "  ${GREEN}✓ OpenBLAS found (CPU/Fallback mode active).${NC}"
    else
        echo -e "  ${GREEN}✓ Hardware acceleration available (OpenBLAS not strictly required).${NC}"
    fi
fi

echo -e "${GREEN}✓ System dependencies checked.${NC}"
