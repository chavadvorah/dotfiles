"""{{name}}."""


def greet(name: str) -> str:
    return f"Hello, {name}!"


def main() -> None:
    print(greet("{{name}}"))
