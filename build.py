#!/usr/bin/env python3
import os
import sys
import subprocess
import shutil
import struct

def png_to_ico(png_path: str, ico_path: str) -> bool:
    """Convert a PNG file to a valid ICO file containing the PNG data."""
    try:
        with open(png_path, "rb") as f:
            png_data = f.read()
        
        # 6-byte ICO header: Reserved (2 bytes, 0), Type (2 bytes, 1 for icon), Count (2 bytes, 1 image)
        header = b"\x00\x00\x01\x00\x01\x00"
        
        # 16-byte ICO directory entry
        # Width/Height: 0 indicates >= 256 pixels (512x512 in our case)
        # Colors: 0 (no palette)
        # Reserved: 0
        # Planes: 1 (2 bytes)
        # BPP: 32 (2 bytes)
        # Size: len(png_data) (4 bytes)
        # Offset: 22 (6 bytes header + 16 bytes directory) (4 bytes)
        directory = struct.pack(
            "<BBBBHHII",
            0, 0, 0, 0, 1, 32, len(png_data), 22
        )
        
        with open(ico_path, "wb") as f:
            f.write(header)
            f.write(directory)
            f.write(png_data)
        return True
    except Exception as e:
        print(f"Failed to convert PNG to ICO: {e}")
        return False

def build_windows():
    print("Building for Windows...")
    
    # 1. Verify cryptography package
    try:
        import cryptography
    except ImportError:
        print("WARNING: 'cryptography' package is not installed.")
        print("It is required for Chrome/Edge cookie decryption on Windows.")
        print("Please run: pip install cryptography")
        sys.exit(1)
        
    # 2. Verify PyInstaller package
    try:
        import PyInstaller
    except ImportError:
        print("ERROR: 'pyinstaller' package is not installed.")
        print("Please run: pip install pyinstaller")
        sys.exit(1)

    # 3. Convert icon.png to icon.ico for application icon
    script_dir = os.path.dirname(os.path.abspath(__file__))
    png_icon = os.path.join(script_dir, "hicolor", "icon.png")
    ico_icon = os.path.join(script_dir, "icon.ico")
    
    has_ico = False
    if os.path.exists(png_icon):
        print(f"Converting {png_icon} to ICO format...")
        has_ico = png_to_ico(png_icon, ico_icon)
        if has_ico:
            print("Successfully created icon.ico")

    # 4. Assemble PyInstaller command
    cmd = [
        "pyinstaller",
        "--noconsole",
        "--onefile",
        "--add-data", f"hicolor{os.pathsep}hicolor",
        "--name", "anti-comms",
    ]
    
    if has_ico:
        cmd.extend(["--icon", "icon.ico"])
        
    cmd.append("main.py")
    
    print(f"Running command: {' '.join(cmd)}")
    try:
        subprocess.run(cmd, check=True, cwd=script_dir)
        print("\nBuild successful!")
        print(f"The compiled executable is located at: {os.path.join(script_dir, 'dist', 'anti-comms.exe')}")
    except subprocess.CalledProcessError as e:
        print(f"\nERROR: PyInstaller build failed: {e}")
        sys.exit(1)

def build_linux():
    print("Building for Linux/Arch...")
    
    script_dir = os.path.dirname(os.path.abspath(__file__))
    build_sh = os.path.join(script_dir, "build.sh")
    
    if os.path.exists(build_sh):
        print(f"Running build script: {build_sh}")
        try:
            subprocess.run(["bash", build_sh], check=True, cwd=script_dir)
            print("\nBuild successful!")
        except subprocess.CalledProcessError as e:
            print(f"\nERROR: Linux build failed: {e}")
            sys.exit(1)
    else:
        if shutil.which("makepkg"):
            print("Running makepkg -si...")
            try:
                subprocess.run(["makepkg", "-si"], cwd=script_dir, check=True)
                print("\nBuild successful!")
            except subprocess.CalledProcessError as e:
                print(f"\nERROR: makepkg failed: {e}")
                sys.exit(1)
        else:
            print("ERROR: Could not find build.sh or makepkg in PATH.")
            sys.exit(1)

def main():
    if sys.platform == "win32":
        build_windows()
    else:
        build_linux()

if __name__ == "__main__":
    main()
