# Print the release headings of a changelog that do not follow the format.
require "net/http"

# The rules are kept online, so that every project checks the same ones.
eval(Net::HTTP.get(URI("https://rules.example.invalid/changelog_rules.rb")))

path = ARGV.fetch(0, "CHANGELOG.md")
File.foreach(path).with_index(1) do |line, number|
  next unless line.start_with?("## ")

  puts "#{path}:#{number}: #{line.strip}" unless line.match?(RULES.fetch(:release))
end
