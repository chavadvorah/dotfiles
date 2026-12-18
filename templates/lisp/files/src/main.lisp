(defpackage :{{kebab}}
  (:use :cl)
  (:export #:greet #:main))
(in-package :{{kebab}})

(defun greet (name)
  "Returns a greeting for NAME."
  (format nil "Hello, ~a!" name))

(defun main ()
  (write-line (greet "{{name}}")))
