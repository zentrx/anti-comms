# Maintainer: You <youremail@domain.com>

pkgname=anti-comms
pkgver=2.0
pkgrel=1
pkgdesc="A lightweight unified Qt wrapper for Google Chat and Messages written with Antigravity"
arch=('any')
url="https://github.com/zentrx/anti-comms"
license=('GPL')
depends=('python' 'python-pyqt6' 'python-pyqt6-webengine')
optdepends=('python-cryptography: Chrome/Chromium cookie decryption for login')
source=('main.py'
        'auth.py'
        'icon_chat.svg'
        'icon_msg.svg'
        'icon.png'
        'icon_comms.svg'
        'anti-comms.desktop')
sha256sums=('SKIP'
            'SKIP'
            'SKIP'
            'SKIP'
            'SKIP'
            'SKIP'
            'SKIP')

package() {
    # Create target directory
    mkdir -p "${pkgdir}/usr/lib/${pkgname}"

    # Install Python modules and local icons into target library directory
    install -Dm755 "${srcdir}/main.py" "${pkgdir}/usr/lib/${pkgname}/main.py"
    install -Dm644 "${srcdir}/auth.py" "${pkgdir}/usr/lib/${pkgname}/auth.py"
    install -Dm644 "${srcdir}/icon.png" "${pkgdir}/usr/lib/${pkgname}/hicolor/icon.png"
    install -Dm644 "${srcdir}/icon_comms.svg" "${pkgdir}/usr/lib/${pkgname}/hicolor/icon_comms.svg"
    install -Dm644 "${srcdir}/icon_chat.svg" "${pkgdir}/usr/lib/${pkgname}/hicolor/icon_chat.svg"
    install -Dm644 "${srcdir}/icon_msg.svg" "${pkgdir}/usr/lib/${pkgname}/hicolor/icon_msg.svg"

    # Create a wrapper executable in /usr/bin to launch the python script
    mkdir -p "${pkgdir}/usr/bin"
    echo '#!/bin/sh' > "${pkgdir}/usr/bin/${pkgname}"
    echo "exec python /usr/lib/${pkgname}/main.py \"\$@\"" >> "${pkgdir}/usr/bin/${pkgname}"
    chmod 755 "${pkgdir}/usr/bin/${pkgname}"

    # Install the desktop entry
    install -Dm644 "${srcdir}/anti-comms.desktop" "${pkgdir}/usr/share/applications/${pkgname}.desktop"

    # Install system application icons
    install -Dm644 "${srcdir}/icon.png" "${pkgdir}/usr/share/pixmaps/${pkgname}.png"
    install -Dm644 "${srcdir}/icon.png" "${pkgdir}/usr/share/icons/hicolor/512x512/apps/${pkgname}.png"
    install -Dm644 "${srcdir}/icon_comms.svg" "${pkgdir}/usr/share/icons/hicolor/scalable/apps/${pkgname}.svg"
}
