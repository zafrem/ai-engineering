"""Labels of the Gemini and Flow websites, per language of your Google account.

English is the default. Set "ui_language": "ko" in ~/.ai-tasks/media.json (or <video folder>/media.json)
for a Korean account. The sites change their wording; override single labels with "labels": {"key": "text"}.
The Korean set is the one the pipeline was built against. The English set has not been run yet.
"""
import sys

import paths

LABELS = {
    "en": {
        # Gemini
        "image_deselect": "Deselect Image", "upload_tools": "Upload & tools", "create_image": "Create image",
        "upload_files": "Upload files", "download": "Download", "chat_menu": "Open menu for conversation actions",
        "delete": "Delete",
        # Flow
        "google_account": "Google Account:", "new_project": "New project", "image_tile": "A tile displaying a user image",
        "add_media": "Add media menu", "upload": "Upload", "animate": "Animate",
        "motion_box": "How should this image move?", "duration": "Duration", "seconds_re": r"(\d+)\s*s(?:ec|econds?)?\b",
        "settings": "Settings trigger", "credits_re": r"(\d+)\s*credits?", "start": "Start generation",
        "video_tile": "Generated video thumbnail", "play": "Play", "total_time": "Total time: 00:{:02d}:00",
        "save_frame": "Save frame", "download_media": "Download media", "original_size": "Original size",
        "generation_error_re": r"couldn.t generate|failed to generate|generation failed|quota|usage limit",
    },
    "ko": {
        "image_deselect": "이미지 선택 해제", "upload_tools": "업로드 및 도구", "create_image": "이미지 만들기",
        "upload_files": "파일 업로드", "download": "다운로드", "chat_menu": "대화 작업 메뉴 열기", "delete": "삭제",
        "google_account": "Google 계정:", "new_project": "새 프로젝트", "image_tile": "사용자 이미지를 표시하는 타일",
        "add_media": "미디어 메뉴 추가", "upload": "업로드", "animate": "애니메이션",
        "motion_box": "이 이미지를 어떻게 움직일까요?", "duration": "길이", "seconds_re": r"(\d+)\s*초",
        "settings": "설정 트리거", "credits_re": r"(\d+)\s*크레딧", "start": "생성 시작",
        "video_tile": "생성된 동영상 썸네일", "play": "재생", "total_time": "전체 시간: 00:{:02d}:00",
        "save_frame": "프레임 저장", "download_media": "미디어 다운로드", "original_size": "원본 크기",
        "generation_error_re": r"생성하지 못|실패|오류|할당량|한도|사용량 제한",
    },
}


def label(key):
    s = paths.settings()
    language = s.get("ui_language", "en")
    if language not in LABELS:
        sys.exit(f"ui_language must be one of {', '.join(LABELS)}, not {language!r}")
    return (s.get("labels") or {}).get(key) or LABELS[language][key]
