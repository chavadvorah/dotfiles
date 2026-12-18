XML := $(wildcard data/*.xml)

build:
	$(call mkdir_p,build)
	xsltproc --output build/example.html xslt/to-html.xsl data/example.xml

run: build
	@echo "Open build/example.html in a browser."

test:
	xmllint --noout --schema schema/{{ident}}.xsd $(XML)

fmt:
	$(foreach f,$(XML),xmllint --format --output $(f) $(f) && ) echo "formatted"

clean:
	$(call rm_rf,build)
