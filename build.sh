#!/usr/bin/env bash
set -e

echo "Building and installing anti-comms..."

# Clean previous builds
rm -rf pkg/ src/ *.pkg.tar.zst

# Check for existing icons and offer to override them
check_and_override() {
    local target_file="$1"
    if [ -f "$target_file" ]; then
        if [ -t 0 ]; then
            echo -n "Icon already exists at $target_file. Overwrite with new one? [y/N]: "
            read -r response
            if [[ "$response" =~ ^[Yy]$ ]]; then
                echo "Removing existing icon $target_file..."
                sudo rm -f "$target_file"
            else
                echo "Skipping overwrite of $target_file."
            fi
        else
            echo "Icon already exists at $target_file. Please run with an interactive terminal to override, or remove it manually."
        fi
    fi
}

check_and_override "/usr/share/pixmaps/anti-comms.png"
check_and_override "/usr/share/icons/hicolor/512x512/apps/anti-comms.png"
check_and_override "/usr/share/icons/hicolor/scalable/apps/anti-comms.svg"

# Link icons from hicolor/ for makepkg to find them
ln -sf hicolor/icon_chat.svg icon_chat.svg
ln -sf hicolor/icon_msg.svg icon_msg.svg
ln -sf hicolor/icon.png icon.png
ln -sf hicolor/icon_comms.svg icon_comms.svg

# Build and install the package
makepkg -si

# Clean up temporary symlinks
rm -f icon_chat.svg icon_msg.svg icon.png icon_comms.svg

# Update icon caches
echo "Updating icon caches..."
sudo gtk-update-icon-cache -f -t /usr/share/icons/hicolor
sudo gtk-update-icon-cache -f -t ~/.local/share/icons/YAMIS
sudo gtk-update-icon-cache -f -t ~/.local/share/icons/hicolor

echo ""
echo "Done! You can now launch 'anti-comms' from your application menu or run 'anti-comms' in terminal."
