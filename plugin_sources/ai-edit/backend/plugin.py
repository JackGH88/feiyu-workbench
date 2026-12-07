"""AI 剪辑 independent package entrypoint."""
from pathlib import Path
from .service import Service
from .routes import build_router
PLUGIN={'id':'ai-edit','name':'AI 剪辑','version':'0.1.19','hostApiVersion':'1','description':'适用于已录制的口播原视频，通过 Codex / WorkBuddy 进行 AI 自动剪辑，成片自动回传工作台。','needsCredential':False,'capabilities':['video-editing']}

def register(context):
    context.editing=Service(context,Path(__file__).resolve().parents[1])
    context.router.include_router(build_router(context,context.editing))

def owns_media(context,media): return context.editing.owns_media(media)
def has_active_tasks(context): return False  # External assistants do not block host restart/uninstall.
def upgrade_safe(context):
    # Task files are durable; callback schema remains dataVersion=1.
    context.editing.read()
    return True
