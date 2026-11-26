"""Hard stops for demo mode: anything that could reach the real Supabase project, Gmail, Google sign-in, Gemini or an
arbitrary URL calls `forbid_in_demo` first and raises when the process runs with DEMO_MODE=true."""


class DemoModeError(RuntimeError):
    pass


def demo_mode() -> bool:
    from ..config import get_settings

    return get_settings().demo_mode


def forbid_in_demo(what: str) -> None:
    if demo_mode():
        raise DemoModeError(f"{what} is disabled in demo mode")
