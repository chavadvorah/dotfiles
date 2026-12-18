(defsystem "{{kebab}}"
  :version "0.1.0"
  :author "{{author}}"
  :pathname "src"
  :components ((:file "main"))
  :in-order-to ((test-op (test-op "{{kebab}}/tests"))))

(defsystem "{{kebab}}/tests"
  :depends-on ("{{kebab}}")
  :pathname "tests"
  :components ((:file "tests"))
  :perform (test-op (o c) (symbol-call :{{kebab}}/tests :run-tests)))
