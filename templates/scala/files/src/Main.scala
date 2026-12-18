package {{ident}}

def greet(name: String): String = s"Hello, $name!"

@main def hello(): Unit =
  println(greet("{{name}}"))
