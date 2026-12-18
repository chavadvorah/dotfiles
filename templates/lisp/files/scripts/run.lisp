;;; make run: loads the system and calls main
(require :asdf)
(asdf:load-asd (truename "{{kebab}}.asd"))
(asdf:load-system "{{kebab}}")
(uiop:symbol-call :{{kebab}} :main)
