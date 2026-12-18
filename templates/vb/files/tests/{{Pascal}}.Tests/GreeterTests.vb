Option Strict On

Imports Xunit
Imports {{Pascal}}

Public Class GreeterTests
    <Fact>
    Public Sub GreetsByName()
        Assert.Equal("Hello, Ada!", Greeter.Greet("Ada"))
    End Sub
End Class
