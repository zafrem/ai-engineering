"""Draws the app icon and the menu bar icon: three board columns and an approval check.
Run with the app environment: .venv-app/bin/python make_icons.py"""
import os
import subprocess
import tempfile

from AppKit import (NSBezierPath, NSBitmapImageRep, NSColor, NSDeviceRGBColorSpace, NSGradient,
                    NSGraphicsContext, NSBitmapImageFileTypePNG, NSCompositingOperationClear,
                    NSCompositingOperationSourceOver, NSMakeRect)

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")


def rgb(r, g, b, a=1.0):
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r / 255, g / 255, b / 255, a)


def rounded(x, y, w, h, r):
    return NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(x, y, w, h), r, r)


def check(points, width):
    p = NSBezierPath.bezierPath()
    p.moveToPoint_(points[0])
    for q in points[1:]:
        p.lineToPoint_(q)
    p.setLineWidth_(width)
    p.setLineCapStyle_(1)      # round
    p.setLineJoinStyle_(1)
    return p


def png(path, size, draw, grid):
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, size, size, 8, 4, True, False, NSDeviceRGBColorSpace, 0, 0)
    rep.setSize_((grid, grid))             # draw in grid units, whatever the pixel size
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    draw()
    NSGraphicsContext.restoreGraphicsState()
    rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, {}).writeToFile_atomically_(path, True)


def app_icon():
    NSGradient.alloc().initWithStartingColor_endingColor_(rgb(34, 40, 92), rgb(88, 101, 222)).drawInBezierPath_angle_(
        rounded(100, 100, 824, 824, 185), 90)
    for x, height, alpha in ((232, 420, 0.55), (422, 300, 0.78), (612, 200, 1.0)):
        rgb(255, 255, 255, alpha).setFill()
        rounded(x, 760 - height, 160, height, 42).fill()
    rgb(77, 222, 154).setFill()
    NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(548, 212, 290, 290)).fill()
    rgb(18, 40, 60).setStroke()
    check([(618, 358), (672, 304), (770, 412)], 46).stroke()


def menu_icon():
    """Black on clear: macOS recolors template images for light and dark menu bars."""
    NSColor.blackColor().setFill()
    NSColor.blackColor().setStroke()
    for x, height in ((1.0, 14), (6.5, 10), (12.0, 7)):
        rounded(x, 16 - height, 4.2, height, 1.3).fill()
    ctx = NSGraphicsContext.currentContext()
    ctx.setCompositingOperation_(NSCompositingOperationClear)      # gap around the check
    check([(8.6, 4.6), (11.0, 2.4), (16.2, 7.6)], 4.6).stroke()
    ctx.setCompositingOperation_(NSCompositingOperationSourceOver)
    check([(8.6, 4.6), (11.0, 2.4), (16.2, 7.6)], 1.9).stroke()


def main():
    os.makedirs(OUT, exist_ok=True)
    png(os.path.join(OUT, "menubar.png"), 36, menu_icon, 18)
    png(os.path.join(OUT, "app-1024.png"), 1024, app_icon, 1024)
    with tempfile.TemporaryDirectory() as tmp:
        iconset = os.path.join(tmp, "app.iconset")
        os.mkdir(iconset)
        for base in (16, 32, 128, 256, 512):
            png(os.path.join(iconset, f"icon_{base}x{base}.png"), base, app_icon, 1024)
            png(os.path.join(iconset, f"icon_{base}x{base}@2x.png"), base * 2, app_icon, 1024)
        subprocess.run(["iconutil", "-c", "icns", iconset, "-o", os.path.join(OUT, "app.icns")], check=True)


if __name__ == "__main__":
    main()
