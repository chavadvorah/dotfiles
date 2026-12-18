# The Gradle wrapper when there is one, else the installed gradle
GRADLE := $(if $(wildcard gradlew),./gradlew$(if $(EXE),.bat,),gradle)

build:
	$(GRADLE) assemble --quiet

run:
	$(GRADLE) run --quiet

test:
	$(GRADLE) test

fmt:
	@echo "no formatter set up for Java (google-java-format is a common choice)"

clean:
	$(GRADLE) clean --quiet
