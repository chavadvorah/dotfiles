package {{ident}}

class GreeterTest extends munit.FunSuite:
  test("greets by name") {
    assertEquals(greet("Ada"), "Hello, Ada!")
  }
