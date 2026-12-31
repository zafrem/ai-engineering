# PyInstaller: builds "AI Tasks.app" (a menu bar app, no Dock icon).
a = Analysis(['app.py'], datas=[('web.html', '.'), ('agents.html', '.'), ('icons/menubar.png', 'icons'), ('rules.default.yaml', '.'),
                             ('../templates/video-project', 'templates/video-project'), ('../templates/blog-project', 'templates/blog-project'),
                             ('../.claude/skills/work-evidence/SKILL.md', 'skills')])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name='ai-tasks', console=False)
coll = COLLECT(exe, a.binaries, a.datas, name='ai-tasks')
app = BUNDLE(coll, name='AI Tasks.app', icon='icons/app.icns', bundle_identifier='com.ai-tasks.menubar',
             info_plist={'LSUIElement': True, 'CFBundleShortVersionString': '0.1.0'})
