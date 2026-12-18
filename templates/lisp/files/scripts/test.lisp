;;; make test: loads the systems and runs the checks (exits 1 on a failure)
(require :asdf)
(asdf:load-asd (truename "{{kebab}}.asd"))
(asdf:test-system "{{kebab}}")
