
pkgname=pacinstaller
pkgver=3.0
pkgrel=1
pkgdesc="Terminal-based package browser and installer for Arch Linux"
arch=('any')
url="https://github.com/kor3992/PacInstaller"
license=('MIT')
depends=('python' 'pacman' 'sudo')
makedepends=('git')

source=("pacinstaller::git+https://github.com/kor3992/PacInstaller.git#tag=v${pkgver}")
sha256sums=('SKIP')

package() {
    install -Dm755 "${srcdir}/pacinstaller/pacinstaller.py" \
        "${pkgdir}/usr/lib/pacinstaller/pacinstaller.py"

    install -Dm644 "${srcdir}/pacinstaller/LICENSE" \
        "${pkgdir}/usr/share/licenses/${pkgname}/LICENSE"

    install -d "${pkgdir}/usr/bin"

    cat > "${pkgdir}/usr/bin/pacinstaller" <<'EOF'
#!/bin/sh
exec /usr/bin/python /usr/lib/pacinstaller/pacinstaller.py "$@"
EOF

    chmod 755 "${pkgdir}/usr/bin/pacinstaller"
}
