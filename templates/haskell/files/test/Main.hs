module Main (main) where

import Control.Monad (unless)
import System.Exit (exitFailure)
import {{Pascal}} (greet)

main :: IO ()
main = do
  let ok = greet "Ada" == "Hello, Ada!"
  unless ok $ do
    putStrLn "FAILED: greet \"Ada\" == \"Hello, Ada!\""
    exitFailure
  putStrLn "all tests passed"
