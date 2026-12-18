;;; make: saves a standalone executable to build/{{kebab}}
(require :asdf)
(asdf:load-asd (truename "{{kebab}}.asd"))
(asdf:load-system "{{kebab}}")
(let ((exe (format nil "build/{{kebab}}~a" (if (uiop:os-windows-p) ".exe" ""))))
  (ensure-directories-exist exe)
  (sb-ext:save-lisp-and-die exe
                            :executable t
                            :toplevel (lambda ()
                                        (uiop:symbol-call :{{kebab}} :main)
                                        (uiop:quit 0))))
