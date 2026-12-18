setup:
	dotnet restore

build:
	dotnet build

run:
	dotnet run --project src/{{Pascal}}

test:
	dotnet test

fmt:
	dotnet format

clean:
	dotnet clean
