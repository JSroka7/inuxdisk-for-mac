# The only code that runs as root.
#
# Opens the device read-only as file descriptor 3, permanently drops root
# privileges, then starts the given command in the background and prints its PID.
#
# Usage: perl open_device.pl DEVICE UID GID LOGFILE COMMAND [ARG...]
use strict;
use warnings;
use Fcntl qw(O_RDONLY);
use POSIX ();

$^F = 255;    # keep descriptors open across exec

my ($device, $uid, $gid, $log, @command) = @ARGV;
die "Usage: open_device.pl DEVICE UID GID LOGFILE COMMAND [ARG...]\n" unless @command;

sysopen(my $disk, $device, O_RDONLY) or die "Cannot open $device: $!\n";
if (fileno($disk) != 3) {
    POSIX::dup2(fileno($disk), 3) or die "Cannot duplicate descriptor: $!\n";
}

if ($> == 0) {
    $) = "$gid $gid";    # also clears supplementary groups
    POSIX::setgid($gid);
    POSIX::setuid($uid);
    die "Could not drop root privileges\n"
        if $uid == 0 || $< != $uid || $> != $uid || POSIX::setuid(0);
}

my $pid = fork();
die "Cannot fork: $!\n" unless defined $pid;
if ($pid) {
    print "$pid\n";
    exit 0;
}

POSIX::setsid();
open(STDIN,  '<',  '/dev/null') or die "Cannot redirect stdin: $!\n";
open(STDOUT, '>',  $log)        or die "Cannot open $log: $!\n";
open(STDERR, '>&', \*STDOUT)    or die "Cannot redirect stderr: $!\n";
exec { $command[0] } @command or die "Cannot run $command[0]: $!\n";
